"""Helpers for turning environment strings into settings values.

Imported from ``QuestBoard.settings`` while Django is still loading, so this
module must not import Django or anything that reads settings.
"""


def parse_admins(entries):
    """Turn ``Name <address>`` strings into the ``(name, email)`` pairs Django wants.

    A bare address is accepted and gets an empty name. Entries without a
    usable address are dropped, so a stray comma cannot produce a recipient
    that silently swallows error mail.
    """
    admins = []
    for entry in entries:
        name, _separator, address = entry.strip().rpartition(" ")
        address = address.strip("<>").strip()
        if address:
            admins.append((name.strip(), address))
    return admins
