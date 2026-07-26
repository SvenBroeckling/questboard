import json
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote, urlparse

import requests
from django.conf import settings


PAGEVIEW_CEILING = Decimal("10000000")
SITELINK_CEILING = Decimal("100")
DEFAULT_USER_AGENT = "QuestBoard RPG catalog/1.0 (Wikimedia API client)"
MAX_RETRY_DELAY_SECONDS = 60.0


def calculate_attention_index(pageviews: int, wikipedia_language_count: int) -> int:
    """Return Wikimedia Attention Index v1 using decimal arithmetic."""
    if pageviews < 0 or wikipedia_language_count < 0:
        raise ValueError("Popularity inputs cannot be negative")

    views = min(
        Decimal(1),
        (Decimal(1) + Decimal(pageviews)).ln() / (Decimal(1) + PAGEVIEW_CEILING).ln(),
    )
    languages = min(
        Decimal(1),
        (Decimal(1) + Decimal(wikipedia_language_count)).ln()
        / (Decimal(1) + SITELINK_CEILING).ln(),
    )
    score = Decimal(1000) * (Decimal("0.85") * views + Decimal("0.15") * languages)
    return int(score.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class ProviderError(RuntimeError):
    pass


class WikimediaClient:
    timeout = (3.05, 20)

    def __init__(
        self,
        *,
        request_delay=0.1,
        max_attempts=3,
        http_get=None,
        sleep=None,
        now=None,
        user_agent=None,
    ):
        self.request_delay = request_delay
        self.max_attempts = max_attempts
        self.http_get = http_get or requests.get
        self.sleep = sleep or time.sleep
        self.now = now or (lambda: datetime.now(UTC))
        self.user_agent = user_agent or getattr(
            settings,
            "RPG_CATALOG_WIKIMEDIA_USER_AGENT",
            DEFAULT_USER_AGENT,
        )
        if (
            not isinstance(self.user_agent, str)
            or not self.user_agent.strip()
            or "\n" in self.user_agent
            or "\r" in self.user_agent
        ):
            raise ValueError("Wikimedia User-Agent must be a non-empty single-line value")
        self._made_request = False

    def _retry_delay(self, retry_after, attempt):
        delay = None
        if retry_after is not None:
            try:
                delay = float(retry_after)
            except (TypeError, ValueError):
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=UTC)
                    now = self.now()
                    if now.tzinfo is None:
                        now = now.replace(tzinfo=UTC)
                    delay = (retry_at - now).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = None
        if delay is None:
            delay = 2 ** (attempt - 1)
        return min(max(delay, 0.0), MAX_RETRY_DELAY_SECONDS)

    def _get_json(self, url, *, params=None):
        if self._made_request and self.request_delay:
            self.sleep(self.request_delay)
        self._made_request = True

        last_error = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.http_get(
                    url,
                    params=params,
                    headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                    timeout=self.timeout,
                )
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    if attempt == self.max_attempts:
                        raise ProviderError(f"Wikimedia returned HTTP {response.status_code}")
                    self.sleep(self._retry_delay(response.headers.get("Retry-After"), attempt))
                    continue
                if 400 <= response.status_code < 500:
                    raise ProviderError(f"Wikimedia returned HTTP {response.status_code}")
                response.raise_for_status()
                return response.json()
            except ProviderError:
                raise
            except (requests.RequestException, ValueError) as exc:
                last_error = exc
                if attempt < self.max_attempts:
                    self.sleep(self._retry_delay(None, attempt))
                    continue
                break
        raise ProviderError(f"Wikimedia request failed: {last_error}") from last_error

    def pageviews(self, language_code: str, title: str, as_of: date) -> int:
        start = as_of - timedelta(days=364)
        article = quote(title.replace(" ", "_"), safe="")
        url = (
            "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
            f"{language_code}.wikipedia/all-access/user/{article}/daily/"
            f"{start:%Y%m%d}00/{as_of:%Y%m%d}00"
        )
        payload = self._get_json(url)
        try:
            items = payload["items"]
            if not isinstance(items, list) or len(items) != 365:
                raise TypeError

            expected_dates = {start + timedelta(days=offset) for offset in range(365)}
            observed_dates = set()
            views = 0
            for item in items:
                if not isinstance(item, dict):
                    raise TypeError
                timestamp = item["timestamp"]
                daily_views = item["views"]
                if not isinstance(timestamp, str) or len(timestamp) != 10:
                    raise TypeError
                item_date = datetime.strptime(timestamp, "%Y%m%d00").date()
                if timestamp != f"{item_date:%Y%m%d}00":
                    raise ValueError
                if item_date not in expected_dates or item_date in observed_dates:
                    raise ValueError
                if type(daily_views) is not int or daily_views < 0:
                    raise TypeError
                observed_dates.add(item_date)
                views += daily_views
            if observed_dates != expected_dates:
                raise ValueError
            return views
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderError("Malformed Wikimedia pageview response") from exc

    def sitelinks(self, wikidata_id: str) -> int:
        payload = self._get_json(
            "https://www.wikidata.org/w/api.php",
            params={
                "action": "wbgetentities",
                "ids": wikidata_id,
                "props": "sitelinks",
                "format": "json",
                "formatversion": 2,
            },
        )
        try:
            sitelinks = payload["entities"][wikidata_id]["sitelinks"]
            return sum(
                1
                for value in sitelinks.values()
                if value.get("title")
                and urlparse(value.get("url", "")).hostname
                and urlparse(value["url"]).hostname.endswith(".wikipedia.org")
            )
        except (KeyError, TypeError) as exc:
            raise ProviderError("Malformed Wikidata sitelink response") from exc


class OfflineWikimediaClient:
    """Read deterministic responses from a documented, compact fixture format."""

    def __init__(self, path):
        try:
            self.responses = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProviderError(f"Cannot read offline response file: {exc}") from exc

    def _value(self, group, key):
        failures = self.responses.get("failures", {}).get(group, {})
        if key in failures:
            raise ProviderError(str(failures[key]))
        try:
            value = self.responses[group][key]
            if not isinstance(value, int) or value < 0:
                raise TypeError
            return value
        except (KeyError, TypeError) as exc:
            raise ProviderError(f"Missing or invalid offline {group} response for {key}") from exc

    def pageviews(self, language_code: str, title: str, as_of: date) -> int:
        return self._value("pageviews", f"{language_code}|{title}")

    def sitelinks(self, wikidata_id: str) -> int:
        return self._value("sitelinks", wikidata_id)


@dataclass(frozen=True)
class PopularityResult:
    pageviews: int
    language_count: int
    score: int
    evidence_status: str
    provider_complete: bool
    details: dict
    failed: bool = False


def collect_popularity(system, client, as_of):
    """Collect one system without writing; preserve its score on provider failure."""
    from .models import RPGSystem

    mappings = getattr(system, "approved_wikipedia_mappings", None)
    if mappings is None:
        mappings = list(system.wikipedia_mappings.filter(is_approved=True))
    has_views = bool(mappings)
    has_sitelinks = bool(system.wikidata_id)

    if not has_views and not has_sitelinks:
        if system.kind == RPGSystem.Kind.EDITION and system.parent_id:
            return PopularityResult(
                0,
                0,
                system.parent.popularity_index,
                RPGSystem.EvidenceStatus.INHERITED,
                True,
                {"inherited_from": system.parent.slug},
            )
        return PopularityResult(0, 0, 0, RPGSystem.EvidenceStatus.NONE, True, {})

    errors = []
    views = 0
    for mapping in mappings:
        try:
            views += client.pageviews(mapping.language_code, mapping.title, as_of)
        except ProviderError as exc:
            errors.append(f"pageviews:{mapping.language_code}:{mapping.title}: {exc}")

    language_count = 0
    if has_sitelinks:
        try:
            language_count = client.sitelinks(system.wikidata_id)
        except ProviderError as exc:
            errors.append(f"sitelinks:{system.wikidata_id}: {exc}")

    if errors:
        return PopularityResult(
            views,
            language_count,
            system.popularity_index,
            RPGSystem.EvidenceStatus.STALE,
            False,
            {"errors": errors},
            failed=True,
        )

    status = (
        RPGSystem.EvidenceStatus.COMPLETE
        if has_views and has_sitelinks
        else RPGSystem.EvidenceStatus.PARTIAL
    )
    return PopularityResult(
        views,
        language_count,
        calculate_attention_index(views, language_count),
        status,
        True,
        {
            "approved_articles": [f"{item.language_code}|{item.title}" for item in mappings],
            "wikidata_id": system.wikidata_id,
        },
    )
