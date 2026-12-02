document.addEventListener("DOMContentLoaded", () => {
  // Theme: Bootstrap reads data-bs-theme on <html>. Every [data-theme-toggle] (account menu,
  // footer) reflects the state through aria-pressed.
  const applyTheme = (theme) => {
    document.documentElement.dataset.bsTheme = theme;
    document.querySelectorAll("[data-theme-toggle]").forEach((toggle) => {
      toggle.setAttribute("aria-pressed", String(theme === "dark"));
    });
  };

  applyTheme(document.documentElement.dataset.bsTheme || "light");
  document.addEventListener("click", (event) => {
    if (!event.target.closest("[data-theme-toggle]")) return;
    const nextTheme = document.documentElement.dataset.bsTheme === "dark" ? "light" : "dark";
    try {
      localStorage.setItem("qb-theme", nextTheme);
    } catch {
      // Private mode: the choice lasts until the next page load.
    }
    applyTheme(nextTheme);
  });

  // Selects and checkboxes marked data-autosubmit submit their form on change (language
  // switch, role selects). The form's own submit button stays for users without JS.
  document.addEventListener("change", (event) => {
    const field = event.target.closest("[data-autosubmit]");
    if (field?.form) field.form.requestSubmit();
  });

  document.addEventListener("focusin", (event) => {
    if (event.target.matches?.("input[readonly]")) event.target.select();
  });

  // Copy buttons: data-copy-target (id of an input) or data-copy-value. Delegated, so
  // buttons inside HTMX swaps work too. data-copy-done-text is shown for two seconds.
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy-target], [data-copy-value]");
    if (!button) return;
    const target = document.getElementById(button.dataset.copyTarget);
    const value = button.dataset.copyValue || target?.value;
    if (!value) return;
    target?.select();
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      if (!target) return;
      document.execCommand("copy");
    }
    button.dataset.copyOriginalText ??= button.textContent;
    button.textContent = button.dataset.copyDoneText || "Copied";
    window.clearTimeout(Number(button.dataset.copyTimer));
    button.dataset.copyTimer = window.setTimeout(() => {
      button.textContent = button.dataset.copyOriginalText;
    }, 2000);
  });

  // Vote rows (includes/vote_row.html): the count and the bar follow the checkbox, so a
  // voter sees their own yes counted before the form is saved.
  const moveVoteCount = (toggle) => {
    const row = toggle?.closest("[data-vote-row]");
    if (!row) return;
    const counter = row.querySelector("[data-vote-count]");
    if (!counter) return;
    const count = Math.max(0, Number(counter.textContent) + (toggle.checked ? 1 : -1));
    counter.textContent = count;
    const total = Number(row.dataset.voteTotal);
    const bar = row.querySelector("[data-vote-bar]");
    if (bar && total > 0) {
      bar.style.setProperty("--qb-vote-share", `${Math.min(100, Math.round((count / total) * 100))}%`);
    }
  };
  document.addEventListener("change", (event) => moveVoteCount(event.target.closest("[data-vote-toggle]")));

  // A one-tap vote (gatherings/partials/poll_votes.html) the server refused or never got: take the
  // tick and the count back. No change event, so this does not post again.
  const takeBackVote = (event) => {
    const toggle = event.target.closest?.("[data-vote-post]")?.querySelector("[data-vote-toggle]");
    if (!toggle) return;
    toggle.checked = !toggle.checked;
    moveVoteCount(toggle);
  };
  document.body.addEventListener("qb:vote-refused", takeBackVote);
  document.body.addEventListener("htmx:responseError", takeBackVote);
  document.body.addEventListener("htmx:sendError", takeBackVote);

  // "Select all dates" (gatherings/partials/vote_form_fields.html). Delegated, so it keeps working
  // after HTMX swaps the vote block. It ticks the rows without change events, so the rows of a
  // one-tap list post nothing. There (data-select-all-url) one request sets all dates or none, and
  // the block the server sends back replaces the list: the page ends in the stored state.
  const syncSelectAll = (fieldset) => {
    const selectAll = fieldset?.querySelector("[data-select-all-date-suggestions]");
    if (!selectAll) return;
    const boxes = Array.from(fieldset.querySelectorAll("[data-vote-toggle]"));
    const ticked = boxes.filter((box) => box.checked).length;
    selectAll.checked = boxes.length > 0 && ticked === boxes.length;
    selectAll.indeterminate = ticked > 0 && ticked < boxes.length;
  };
  const syncAllSelectAlls = () => document.querySelectorAll(".qb-vote-fieldset").forEach(syncSelectAll);
  // In-flight guard: while one save of the list is on its way, select-all and the rows wait, so
  // two answers cannot arrive out of order and show an older state than the stored one.
  const setVotesBusy = (fieldset, busy, { rows = false } = {}) => {
    const controls = [fieldset?.querySelector("[data-select-all-date-suggestions]")];
    if (rows) controls.push(...fieldset.querySelectorAll("[data-vote-toggle]"));
    controls.forEach((control) => {
      if (!control || control.hasAttribute("data-vote-closed")) return;
      control.disabled = busy;
    });
  };
  const rowSaveEvent = (event) => event.target.closest?.("[data-vote-post]")?.closest(".qb-vote-fieldset");
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const fieldset = rowSaveEvent(event);
    if (!fieldset) return;
    fieldset.dataset.votesInFlight = Number(fieldset.dataset.votesInFlight || 0) + 1;
    setVotesBusy(fieldset, true);
  });
  document.body.addEventListener("htmx:afterRequest", (event) => {
    const fieldset = rowSaveEvent(event);
    if (!fieldset) return;
    const pending = Math.max(0, Number(fieldset.dataset.votesInFlight || 0) - 1);
    fieldset.dataset.votesInFlight = pending;
    if (pending === 0) setVotesBusy(fieldset, false);
  });
  const saveAllVotes = async (selectAll) => {
    const fieldset = selectAll.closest(".qb-vote-fieldset");
    setVotesBusy(fieldset, true, { rows: true });
    const body = new FormData();
    body.append("csrfmiddlewaretoken", selectAll.form.querySelector("[name=csrfmiddlewaretoken]").value);
    body.append("all_dates", selectAll.checked ? "1" : "0");
    try {
      const response = await fetch(selectAll.dataset.selectAllUrl, {
        method: "POST",
        body,
        headers: { "HX-Request": "true" },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      htmx.swap("#poll-votes", await response.text(), { swapStyle: "outerHTML" }, { select: "#poll-votes" });
    } catch {
      // Not saved: show what the server has.
      await htmx
        .ajax("GET", window.location.href, { target: "#poll-votes", select: "#poll-votes", swap: "outerHTML" })
        .catch(() => {});
    } finally {
      // The swap brings new controls; these only stay if it never happened.
      if (fieldset.isConnected) setVotesBusy(fieldset, false, { rows: true });
    }
  };
  document.addEventListener("change", (event) => {
    const selectAll = event.target.closest?.("[data-select-all-date-suggestions]");
    if (selectAll) {
      selectAll.closest(".qb-vote-fieldset").querySelectorAll("[data-vote-toggle]").forEach((box) => {
        if (box.disabled || box.checked === selectAll.checked) return;
        box.checked = selectAll.checked;
        moveVoteCount(box);
      });
      if (selectAll.dataset.selectAllUrl) saveAllVotes(selectAll);
      return;
    }
    if (event.target.closest?.("[data-vote-toggle]")) syncSelectAll(event.target.closest(".qb-vote-fieldset"));
  });
  syncAllSelectAlls();
  document.body.addEventListener("htmx:afterSettle", syncAllSelectAlls);

  // Page tabs ([data-tabs] with role="tab" links to their panels, e.g. the fellowship gathering
  // page). The URL hash names the open tab, so links to #manage, reloads and back/forward agree.
  // A hash pointing inside a panel opens that panel. Without a hash the server's choice stays.
  const tabsOf = (tabList) => [...tabList.querySelectorAll('[role="tab"]')];
  const showTab = (tab) => {
    tabsOf(tab.closest("[data-tabs]")).forEach((other) => {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      other.tabIndex = selected ? 0 : -1;
      const panel = document.getElementById(other.getAttribute("aria-controls"));
      if (panel) panel.hidden = !selected;
    });
  };
  const hashTarget = () => {
    if (location.hash.length <= 1) return null;
    try {
      return document.getElementById(decodeURIComponent(location.hash.slice(1)));
    } catch (error) {
      return null; // A malformed hash such as #%E0 names no element.
    }
  };
  const tabForHash = (tabList) => {
    const target = hashTarget();
    if (!target) return null;
    return tabsOf(tabList).find((tab) => {
      const panel = document.getElementById(tab.getAttribute("aria-controls"));
      return panel && panel.contains(target);
    });
  };
  const syncTabsWithHash = (fallbackToFirst) => {
    document.querySelectorAll("[data-tabs]").forEach((tabList) => {
      const tab = tabForHash(tabList) || (fallbackToFirst ? tabsOf(tabList)[0] : null);
      if (tab) {
        const wasHidden = tab.getAttribute("aria-selected") !== "true";
        showTab(tab);
        // The browser could not scroll to an element of a hidden panel; do it now. A link to the
        // panel itself keeps the page where it is, so the tabs stay in view.
        const target = hashTarget();
        if (wasHidden && target && target.id !== tab.getAttribute("aria-controls")) target.scrollIntoView();
      } else {
        const selected = tabsOf(tabList).find((other) => other.getAttribute("aria-selected") === "true");
        if (selected) showTab(selected);
      }
    });
  };
  const selectTab = (tab, { focus = false, replace = false } = {}) => {
    if (tab.getAttribute("aria-selected") !== "true") {
      // pushState fires no hashchange and does not scroll: the tabs stay where they are. Arrow keys
      // replace the entry, so going back skips the tabs passed on the way.
      history[replace ? "replaceState" : "pushState"](null, "", tab.getAttribute("href"));
      showTab(tab);
    }
    if (focus) tab.focus();
  };
  syncTabsWithHash(false);
  window.addEventListener("hashchange", () => syncTabsWithHash(true));
  document.addEventListener("click", (event) => {
    const tab = event.target.closest('[data-tabs] [role="tab"]');
    if (!tab || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    selectTab(tab);
  });
  document.addEventListener("keydown", (event) => {
    const tab = event.target.closest('[data-tabs] [role="tab"]');
    if (!tab) return;
    const tabs = tabsOf(tab.closest("[data-tabs]"));
    const index = tabs.indexOf(tab);
    const next = {
      ArrowLeft: tabs[(index - 1 + tabs.length) % tabs.length],
      ArrowRight: tabs[(index + 1) % tabs.length],
      Home: tabs[0],
      End: tabs[tabs.length - 1],
    }[event.key];
    if (event.key === " ") {
      event.preventDefault();
      selectTab(tab);
    } else if (next) {
      event.preventDefault();
      selectTab(next, { focus: true, replace: true });
    }
  });

  // RPG preference search dropdowns: close with Escape or an outside click.
  // Delegated listeners keep working after HTMX swaps the results or cards.
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") {
      return;
    }
    const searchInput = event.target.closest?.(".qb-rpg-search input[type='search']");
    const combobox = searchInput?.closest(".qb-rpg-combobox");
    const results = combobox?.querySelector(".qb-rpg-results");
    if (results && results.innerHTML.trim() !== "") {
      results.innerHTML = "";
      // Keep the browser's native Escape-to-clear from re-triggering a search.
      event.preventDefault();
    }
  });

  document.addEventListener("click", (event) => {
    document.querySelectorAll(".qb-rpg-combobox").forEach((combobox) => {
      const results = combobox.querySelector(".qb-rpg-results");
      if (results && results.innerHTML.trim() !== "" && !combobox.contains(event.target)) {
        results.innerHTML = "";
      }
    });
  });

  const notificationToggle = document.getElementById("id_notifications_enabled");
  const notificationEmail = document.getElementById("notification-email-collapse");
  if (notificationToggle && notificationEmail && window.bootstrap) {
    const collapse = bootstrap.Collapse.getOrCreateInstance(notificationEmail, { toggle: false });
    notificationToggle.addEventListener("change", () => {
      if (notificationToggle.checked) {
        collapse.show();
      } else {
        collapse.hide();
      }
    });
  }

  let activePopover = null;
  const closePopover = () => {
    activePopover?.dispose();
    activePopover = null;
  };
  const csrfToken = document.cookie.split(";").map((item) => item.trim()).find((item) => item.startsWith("csrftoken="))?.split("=")[1];

  // A page shows at most one calendar, but scoping through [data-calendar-section] keeps the
  // toolbar, the mode description and the hint wired to the grid they belong to.
  const calendarSectionFor = (element) => element?.closest("[data-calendar-section]") || document;
  const calendarFor = (element) =>
    calendarSectionFor(element).querySelector("[data-fellowship-calendar]")
    || document.querySelector("[data-fellowship-calendar]");
  const isCalendarEditing = (calendar) => Boolean(calendar?.classList.contains("qb-calendar-editing"));

  const updateAvailabilityHint = (calendar, delta) => {
    const hint = calendarSectionFor(calendar).querySelector("[data-availability-hint]");
    if (!hint) return;
    const counter = hint.querySelector("[data-availability-hint-count]");
    const count = Math.max(0, Number(counter?.textContent || 0) + delta);
    if (counter) counter.textContent = count;
    hint.querySelector("[data-availability-hint-empty]")?.toggleAttribute("hidden", count > 0);
    hint.querySelector("[data-availability-hint-filled]")?.toggleAttribute("hidden", count === 0);
  };

  // `available` is the state to end up in, or null to simply flip the day.
  const pendingDays = new WeakSet();
  const applyAvailability = async (calendar, day, available) => {
    const isOwn = day.classList.contains("qb-calendar-day--own-availability");
    if (pendingDays.has(day) || available === isOwn) return;
    pendingDays.add(day);
    day.classList.remove("qb-calendar-day--error");
    try {
      const response = await fetch(calendar.dataset.toggleUrl, {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRFToken": decodeURIComponent(csrfToken || "") },
        body: new URLSearchParams({ date: day.dataset.date }),
      });
      if (!response.ok) throw new Error("Availability update failed");
      const result = await response.json();
      day.dataset.availabilityCount = result.count;
      day.classList.toggle("qb-calendar-day--own-availability", result.available);
      day.classList.toggle("qb-calendar-day--available", result.count > 0);
      day.classList.toggle("qb-calendar-day--all-available", result.count > 0 && result.count === Number(day.dataset.memberCount));
      day.setAttribute("aria-pressed", String(result.available));
      day.querySelector(".qb-calendar-day-availability").textContent = result.count;
      updateAvailabilityHint(calendar, result.available ? 1 : -1);
    } catch {
      day.classList.add("qb-calendar-day--error");
    } finally {
      pendingDays.delete(day);
    }
  };

  // Availability is entered in runs, so a pointer drag paints a whole stretch of days.
  let paint = null;
  const paintDay = (day) => {
    if (!paint?.active || paint.dates.has(day.dataset.date) || !paint.calendar.contains(day)) return;
    paint.dates.add(day.dataset.date);
    applyAvailability(paint.calendar, day, paint.available);
  };
  const stopPainting = () => {
    if (paint) paint.active = false;
  };

  document.addEventListener("pointerdown", (event) => {
    const day = event.target.closest("[data-calendar-day]");
    if (!day || event.button !== 0) return;
    // Touch drags stay available for scrolling; a tap is handled as a plain click.
    if (event.pointerType === "touch") return;
    const calendar = calendarFor(day);
    if (!isCalendarEditing(calendar)) return;
    event.preventDefault();
    closePopover();
    paint = {
      calendar,
      active: true,
      available: !day.classList.contains("qb-calendar-day--own-availability"),
      dates: new Set(),
    };
    paintDay(day);
  });
  document.addEventListener("pointerover", (event) => {
    if (!paint?.active) return;
    const day = event.target.closest("[data-calendar-day]");
    if (day) paintDay(day);
  });
  document.addEventListener("pointerup", stopPainting);
  document.addEventListener("pointercancel", stopPainting);
  window.addEventListener("blur", stopPainting);

  document.addEventListener("change", (event) => {
    const editToggle = event.target.closest("[data-calendar-edit-toggle]");
    if (!editToggle) return;
    const section = calendarSectionFor(editToggle);
    const calendar = calendarFor(editToggle);
    if (!calendar) return;
    const editing = editToggle.checked;
    closePopover();
    calendar.classList.toggle("qb-calendar-editing", editing);
    const description = section.querySelector("[data-calendar-mode-description]");
    if (description) {
      description.textContent = editing ? editToggle.dataset.editDescription : editToggle.dataset.viewDescription;
    }
    // The weekday shortcut only exists while editing, so it only explains itself there.
    calendar.querySelectorAll("[data-calendar-weekday]").forEach((weekday) => {
      if (editing) {
        weekday.title = editToggle.dataset.weekdayTitle;
      } else {
        weekday.removeAttribute("title");
      }
    });
    // Paging to another year is a full page load, so carry the mode in the URL.
    section.querySelectorAll("[data-calendar-year-link]").forEach((link) => {
      const url = new URL(link.href, window.location.href);
      if (editing) {
        url.searchParams.set("edit", "1");
      } else {
        url.searchParams.delete("edit");
      }
      link.href = `${url.pathname}${url.search}`;
    });
  });

  document.addEventListener("click", async (event) => {
    const calendarCreate = event.target.closest("[data-calendar-create]");
    if (calendarCreate) {
      const modalElement = document.getElementById("calendar-create-gathering-modal");
      if (!modalElement || !window.bootstrap) return;
      event.preventDefault();
      closePopover();
      modalElement.querySelector("[data-calendar-fixed-form]").reset();
      modalElement.querySelector("[data-calendar-create-date]").textContent = calendarCreate.dataset.dateLabel;
      modalElement.querySelector("[data-calendar-poll-link]").href = calendarCreate.dataset.pollUrl || calendarCreate.href;
      modalElement.querySelector("[data-calendar-fixed-date]").value = calendarCreate.dataset.date;
      modalElement.querySelector("[data-calendar-create-choices]").classList.remove("d-none");
      modalElement.querySelector("[data-calendar-fixed-form]").classList.add("d-none");
      bootstrap.Modal.getOrCreateInstance(modalElement).show();
      return;
    }
    const fixedChoice = event.target.closest("[data-calendar-fixed-choice]");
    if (fixedChoice) {
      const modalElement = document.getElementById("calendar-create-gathering-modal");
      modalElement.querySelector("[data-calendar-create-choices]").classList.add("d-none");
      modalElement.querySelector("[data-calendar-fixed-form]").classList.remove("d-none");
      return;
    }
    const createBack = event.target.closest("[data-calendar-create-back]");
    if (createBack) {
      const modalElement = document.getElementById("calendar-create-gathering-modal");
      modalElement.querySelector("[data-calendar-fixed-form]").classList.add("d-none");
      modalElement.querySelector("[data-calendar-create-choices]").classList.remove("d-none");
      return;
    }
    // Mouse-only shortcut for groups that play on a fixed weekday.
    const weekday = event.target.closest("[data-calendar-weekday]");
    if (weekday) {
      const calendar = calendarFor(weekday);
      if (!isCalendarEditing(calendar)) return;
      const days = Array.from(weekday.closest(".qb-calendar-month").querySelectorAll(
        `[data-calendar-day][data-weekday="${Number(weekday.dataset.calendarWeekday)}"]`,
      ));
      if (days.length === 0) return;
      closePopover();
      const available = days.some((day) => !day.classList.contains("qb-calendar-day--own-availability"));
      days.forEach((day) => applyAvailability(calendar, day, available));
      return;
    }
    const calendarDay = event.target.closest("[data-calendar-day]");
    const calendar = calendarFor(calendarDay);
    if (!calendarDay || !calendar) {
      if (!event.target.closest(".popover")) closePopover();
      return;
    }
    if (!isCalendarEditing(calendar)) {
      closePopover();
      const template = document.getElementById(calendarDay.dataset.popoverTemplate);
      if (!template || !window.bootstrap) return;
      activePopover = new bootstrap.Popover(calendarDay, {
        container: "body", content: template.innerHTML, html: true, placement: "auto", title: calendarDay.dataset.label,
        trigger: "manual", sanitize: false,
      });
      activePopover.show();
      return;
    }
    // A drag already handled this day; the click that ends it must not undo the change.
    if (paint?.dates.has(calendarDay.dataset.date)) {
      paint = null;
      return;
    }
    closePopover();
    await applyAvailability(calendar, calendarDay, null);
  });

  document.querySelectorAll("[data-fellowship-calendar].qb-calendar-editing").forEach((calendar) => {
    const title = calendarSectionFor(calendar).querySelector("[data-calendar-edit-toggle]")?.dataset.weekdayTitle;
    if (title) calendar.querySelectorAll("[data-calendar-weekday]").forEach((weekday) => { weekday.title = title; });
  });

  // Twelve months is a long scroll, and only the months ahead are worth marking. This only
  // runs on a fresh navigation: on a reload or a back/forward the browser restores the
  // previous scroll position, and coming back from a gathering should not yank the page
  // away from where it was left. requestAnimationFrame is deliberately not used here - it
  // never fires while the tab is in the background, so the page would open at the top.
  const scrollToCurrentMonth = () => {
    if (window.location.hash || window.scrollY > 0) return;
    if (performance.getEntriesByType("navigation")[0]?.type !== "navigate") return;
    // "instant" because Bootstrap sets scroll-behavior: smooth on the root: a smooth scroll
    // would animate a thousand pixels on every page open, and it is driven by the compositor,
    // so it never runs at all while the tab is in the background.
    document.querySelector("[data-calendar-current-month]")?.scrollIntoView({ block: "start", inline: "start", behavior: "instant" });
  };
  if (document.readyState === "complete") {
    scrollToCurrentMonth();
  } else {
    window.addEventListener("load", scrollToCurrentMonth, { once: true });
  }

  const discordToggle = document.getElementById("id_post_to_discord");
  const discordSettings = document.getElementById("discord-settings-collapse");
  if (discordToggle && discordSettings && window.bootstrap) {
    const collapse = bootstrap.Collapse.getOrCreateInstance(discordSettings, { toggle: false });
    discordToggle.addEventListener("change", () => {
      if (discordToggle.checked) {
        collapse.show();
      } else {
        collapse.hide();
      }
    });
  }

  const suggestionRows = document.querySelector("[data-suggestion-rows]");
  const suggestionTemplate = document.getElementById("date-suggestion-template");
  const addSuggestionButton = document.querySelector("[data-add-suggestion]");
  // The management form sits next to the rows; its name gives the formset prefix
  // ("suggestions" on the poll form, "admin_suggestions" on the gathering admin page).
  const totalSuggestionForms = suggestionRows?.parentElement.querySelector('input[name$="-TOTAL_FORMS"]');
  const suggestionPrefix = totalSuggestionForms?.name.replace(/-TOTAL_FORMS$/, "");
  const applySeriesButton = document.querySelector("[data-apply-series]");
  const seriesStart = document.querySelector("[data-series-start]");
  const seriesEnd = document.querySelector("[data-series-end]");
  const seriesPattern = document.querySelector("[data-series-pattern]");
  const seriesWeekday = document.querySelector("[data-series-weekday]");
  const seriesTime = document.querySelector("[data-series-time]");
  const seriesError = document.querySelector("[data-series-error]");

  const formatDateValue = (date) => {
    const year = date.getFullYear();
    const month = String(date.getMonth() + 1).padStart(2, "0");
    const day = String(date.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
  };

  const parseDateValue = (value) => {
    if (!value) {
      return null;
    }
    const [year, month, day] = value.split("-").map((part) => Number.parseInt(part, 10));
    if (!year || !month || !day) {
      return null;
    }
    return new Date(year, month - 1, day);
  };

  const addDays = (date, days) => {
    const nextDate = new Date(date);
    nextDate.setDate(nextDate.getDate() + days);
    return nextDate;
  };

  const renumberSuggestionRows = () => {
    if (!suggestionRows || !totalSuggestionForms) {
      return;
    }
    suggestionRows.querySelectorAll("[data-suggestion-row]").forEach((row, index) => {
      row.querySelectorAll("input, label").forEach((element) => {
        ["name", "id", "for"].forEach((attribute) => {
          const value = element.getAttribute(attribute);
          if (value) {
            element.setAttribute(
              attribute,
              value.replace(new RegExp(`${suggestionPrefix}-\\d+-`, "g"), `${suggestionPrefix}-${index}-`),
            );
          }
        });
      });
    });
    totalSuggestionForms.value = suggestionRows.querySelectorAll("[data-suggestion-row]").length;
  };

  const addSuggestionRow = () => {
    if (!suggestionRows || !suggestionTemplate || !totalSuggestionForms) {
      return null;
    }
    const emptyRow = Array.from(suggestionRows.querySelectorAll("[data-suggestion-row]")).find((row) => {
      const dateInput = row.querySelector('input[name$="-date"]');
      const timeInput = row.querySelector('input[name$="-time"]');
      return dateInput && timeInput && !dateInput.value && !timeInput.value;
    });
    if (emptyRow) {
      return emptyRow;
    }
    const index = Number.parseInt(totalSuggestionForms.value, 10);
    const html = suggestionTemplate.innerHTML.replaceAll("__prefix__", index);
    suggestionRows.insertAdjacentHTML("beforeend", html);
    totalSuggestionForms.value = index + 1;
    return suggestionRows.querySelector("[data-suggestion-row]:last-child");
  };

  const setSuggestionRow = (row, date, time) => {
    if (!row) {
      return;
    }
    const dateInput = row.querySelector('input[name$="-date"]');
    const timeInput = row.querySelector('input[name$="-time"]');
    if (dateInput) {
      dateInput.value = date;
    }
    if (timeInput) {
      timeInput.value = time || "";
    }
  };

  const buildSeriesDates = (start, end, pattern, weekday) => {
    const dates = [];
    let current = new Date(start);
    while (current <= end) {
      if (pattern === "daily") {
        dates.push(new Date(current));
        current = addDays(current, 1);
      } else if (pattern === "every_second_day") {
        dates.push(new Date(current));
        current = addDays(current, 2);
      } else if (pattern === "weekend_days") {
        // Saturday and Sunday, as the option label says.
        if ([6, 0].includes(current.getDay())) {
          dates.push(new Date(current));
        }
        current = addDays(current, 1);
      } else {
        if (current.getDay() === weekday) {
          dates.push(new Date(current));
          current = addDays(current, pattern === "every_second_week_weekday" ? 14 : 7);
        } else {
          current = addDays(current, 1);
        }
      }
    }
    return dates;
  };

  const showSeriesError = (message) => {
    if (!seriesError) {
      return;
    }
    seriesError.textContent = message;
    seriesError.classList.remove("d-none");
    seriesError.focus();
  };

  const clearSeriesError = () => {
    if (!seriesError) {
      return;
    }
    seriesError.textContent = "";
    seriesError.classList.add("d-none");
  };

  if (suggestionRows && suggestionTemplate && addSuggestionButton && totalSuggestionForms) {
    addSuggestionButton.addEventListener("click", () => {
      const row = addSuggestionRow();
      row?.querySelector('input[name$="-date"]')?.focus();
    });

    suggestionRows.addEventListener("click", (event) => {
      const removeButton = event.target.closest("[data-remove-suggestion]");
      if (!removeButton) {
        return;
      }
      const row = removeButton.closest("[data-suggestion-row]");
      if (row && suggestionRows.querySelectorAll("[data-suggestion-row]").length > 1) {
        row.remove();
        renumberSuggestionRows();
      }
    });

    if (applySeriesButton && seriesStart && seriesEnd && seriesPattern && seriesWeekday) {
      applySeriesButton.addEventListener("click", () => {
        clearSeriesError();
        const start = parseDateValue(seriesStart.value);
        const end = parseDateValue(seriesEnd.value);
        if (!start || !end) {
          showSeriesError(applySeriesButton.dataset.missingDatesError || "Choose a start and end date.");
          return;
        }
        if (start > end) {
          showSeriesError(applySeriesButton.dataset.invalidRangeError || "The end date must be after the start date.");
          return;
        }
        const dates = buildSeriesDates(
          start,
          end,
          seriesPattern.value,
          Number.parseInt(seriesWeekday.value, 10),
        );
        if (dates.length === 0) {
          showSeriesError(applySeriesButton.dataset.emptySeriesError || "No dates match this series.");
          return;
        }
        dates.forEach((date) => {
          setSuggestionRow(addSuggestionRow(), formatDateValue(date), seriesTime ? seriesTime.value : "");
        });
        const modalElement = document.getElementById("dateSeriesModal");
        if (modalElement && window.bootstrap) {
          bootstrap.Modal.getOrCreateInstance(modalElement).hide();
        }
      });
    }
  }

  // Keep deep-linkable UI state in the query string. replaceState rather than
  // pushState: revealing more of a feed is not a navigation step, but a reload,
  // a shared link or a restored tab should land on the same view.
  const syncUrlParam = (name, value) => {
    const url = new URL(window.location.href);
    if (value === null) {
      url.searchParams.delete(name);
    } else {
      url.searchParams.set(name, value);
    }
    window.history.replaceState(window.history.state, "", url);
  };

  document.querySelectorAll("[data-url-state]").forEach((panel) => {
    const param = panel.dataset.urlState;
    panel.addEventListener("shown.bs.collapse", (event) => {
      if (event.target === panel) syncUrlParam(param, "1");
    });
    panel.addEventListener("hidden.bs.collapse", (event) => {
      if (event.target === panel) syncUrlParam(param, null);
    });
  });

  // Modals with a form put the cursor in their first field, and back into the field an HTMX
  // re-render marked invalid.
  document.addEventListener("shown.bs.modal", (event) => {
    if (!event.target.matches("[data-focus-first-field]")) return;
    event.target.querySelector("input:not([type=hidden]), select, textarea")?.focus();
  });
  document.body.addEventListener("htmx:afterSettle", (event) => {
    event.detail?.elt?.closest?.(".modal.show")?.querySelector(".is-invalid")?.focus();
  });

  document.body.addEventListener("htmx:afterSwap", (event) => {
    // Only the activity pager, so unrelated HTMX swaps leave the URL alone.
    if (!event.detail?.requestConfig?.elt?.closest?.("[data-activity-pager]")) {
      return;
    }
    const loaded = document.getElementById("fellowship-activity-pager")?.dataset.activityPage;
    if (loaded) syncUrlParam("activity_page", loaded);
  });
});
