"""The replaceable demo data. Keys are stable identifiers for saved picks."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Pick:
    key: str
    title: str
    detail: str


@dataclass(frozen=True)
class Collection:
    slug: str
    name: str
    icon: str
    picks: tuple[Pick, ...]


COLLECTIONS = (
    Collection(
        "trips",
        "Day trips",
        "art/train.svg",
        (
            Pick(
                "brighton",
                "London to Brighton",
                "Start at the Royal Pavilion, wander the Lanes and finish with chips on the pier.",
            ),
            Pick(
                "bath",
                "Bristol to Bath",
                "Walk along the Avon to Pulteney Bridge, then visit the Roman Baths.",
            ),
            Pick(
                "york",
                "Leeds to York",
                "Follow the city walls to the Minster, then explore the Shambles.",
            ),
        ),
    ),
    Collection(
        "music",
        "Music",
        "art/tape.svg",
        (
            Pick(
                "dummy",
                "Dummy",
                "Portishead · 1994. A Bristol trip-hop record for a rainy train ride.",
            ),
            Pick(
                "debut",
                "Debut",
                "Björk · 1993. Try this mix of house and art pop for a walk through the city.",
            ),
            Pick(
                "endtroducing",
                "Endtroducing.....",
                "DJ Shadow · 1996. A late-night listen built from samples and dusty drum breaks.",
            ),
        ),
    ),
)

PICKS = {pick.key: pick for collection in COLLECTIONS for pick in collection.picks}
