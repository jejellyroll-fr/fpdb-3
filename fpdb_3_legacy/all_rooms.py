"""Read-only selection of configured hero identities across rooms."""

from __future__ import annotations

from dataclasses import dataclass

ALL_ROOMS = ("all_rooms",)


@dataclass(frozen=True)
class AllRoomsProfile:
    """The union of configured room aliases and explicit hero-profile links."""

    links: tuple[tuple[str, str], ...]

    def aliases_by_site(self) -> dict[str, list[str]]:
        result: dict[str, list[str]] = {}
        for site, alias in self.links:
            result.setdefault(site, []).append(alias)
        return result

    def sites(self) -> list[str]:
        return list(self.aliases_by_site())


def all_rooms_profile(config, profile_name: str | None = None) -> AllRoomsProfile:
    """Use one hero profile, falling back to configured room aliases if none exists."""
    profiles = config.get_hero_profiles()
    profile = profiles.get(profile_name) if profile_name else None
    if profile is None:
        profile = config.get_default_hero_profile()
    if profile is not None:
        links = profile.links
    else:
        links = [
            (site, alias) for site in config.get_supported_sites() for alias in config.get_hero_aliases(site) if alias
        ]
    return AllRoomsProfile(tuple(dict.fromkeys((site, alias) for site, alias in links if site and alias)))
