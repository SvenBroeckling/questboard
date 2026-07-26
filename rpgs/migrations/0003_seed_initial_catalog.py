from django.db import migrations


# Names and slugs are intentionally kept as migration-local data. Long-tail
# entries omit uncertain identity metadata rather than guessing identifiers.
FAMILIES = [
    ("dungeons-and-dragons", "Dungeons & Dragons"),
    ("pathfinder", "Pathfinder Roleplaying Game"),
    ("call-of-cthulhu", "Call of Cthulhu"),
    ("warhammer-fantasy-roleplay", "Warhammer Fantasy Roleplay"),
    ("shadowrun", "Shadowrun"),
    ("cyberpunk", "Cyberpunk"),
    ("traveller", "Traveller"),
    ("vampire-the-masquerade", "Vampire: The Masquerade"),
    ("werewolf-the-apocalypse", "Werewolf: The Apocalypse"),
    ("mage-the-ascension", "Mage: The Ascension"),
    ("savage-worlds", "Savage Worlds"),
    ("fate", "Fate"),
    ("gurps", "GURPS"),
    ("runequest", "RuneQuest"),
    ("star-wars-roleplaying", "Star Wars Roleplaying Game"),
    ("starfinder", "Starfinder"),
    ("alien-rpg", "Alien: The Roleplaying Game"),
    ("the-one-ring", "The One Ring"),
    ("fallout-rpg", "Fallout: The Roleplaying Game"),
    ("dune-adventures-in-the-imperium", "Dune: Adventures in the Imperium"),
    ("mutants-and-masterminds", "Mutants & Masterminds"),
    ("marvel-multiverse-rpg", "Marvel Multiverse Role-Playing Game"),
    ("daggerheart", "Daggerheart"),
    ("draw-steel", "Draw Steel"),
    ("coyote-and-crow", "Coyote & Crow"),
    ("wanderhome", "Wanderhome"),
    ("thousand-year-old-vampire", "Thousand Year Old Vampire"),
    ("forbidden-lands", "Forbidden Lands"),
    ("mutant-year-zero", "Mutant: Year Zero"),
    ("vaesen", "Vaesen"),
    ("blade-runner-rpg", "Blade Runner: The Roleplaying Game"),
    ("symbaroum", "Symbaroum"),
    ("coriolis", "Coriolis: The Third Horizon"),
    ("earthdawn", "Earthdawn"),
    ("exalted", "Exalted"),
    ("scion", "Scion"),
    ("numenera", "Numenera"),
    ("cypher-system", "Cypher System"),
    ("13th-age", "13th Age"),
    ("fantasy-age", "Fantasy AGE"),
    ("dragon-age-rpg", "Dragon Age Roleplaying Game"),
    ("the-expanse-rpg", "The Expanse Roleplaying Game"),
    ("genesys", "Genesys"),
    ("legend-of-the-five-rings", "Legend of the Five Rings Roleplaying Game"),
    ("warhammer-40000-roleplay", "Warhammer 40,000 Roleplay"),
    ("age-of-sigmar-soulbound", "Warhammer Age of Sigmar: Soulbound"),
    ("wrath-and-glory", "Wrath & Glory"),
    ("imperium-maledictum", "Imperium Maledictum"),
    ("conan-2d20", "Robert E. Howard's Conan: Adventures in an Age Undreamed Of"),
    ("john-carter-of-mars", "John Carter of Mars Roleplaying Game"),
    ("sta", "Star Trek Adventures"),
    ("infinity-rpg", "Infinity: The Roleplaying Game"),
    ("achtung-cthulhu", "Achtung! Cthulhu"),
    ("tales-from-the-loop", "Tales from the Loop"),
    ("things-from-the-flood", "Things from the Flood"),
    ("twilight-2000", "Twilight: 2000"),
    ("mork-borg", "Mörk Borg"),
    ("cy-borg", "CY_BORG"),
    ("pirate-borg", "PIRATE BORG"),
    ("into-the-odd", "Into the Odd"),
    ("electric-bastionland", "Electric Bastionland"),
    ("cairn", "Cairn"),
    ("knave", "Knave"),
    ("maze-rats", "Maze Rats"),
    ("old-school-essentials", "Old-School Essentials"),
    ("basic-fantasy-rpg", "Basic Fantasy Role-Playing Game"),
    ("swords-and-wizardry", "Swords & Wizardry"),
    ("labyrinth-lord", "Labyrinth Lord"),
    ("osric", "OSRIC"),
    ("dcc-rpg", "Dungeon Crawl Classics Role Playing Game"),
    ("mutant-crawl-classics", "Mutant Crawl Classics"),
    ("troika", "Troika!"),
    ("the-black-hack", "The Black Hack"),
    ("whitehack", "Whitehack"),
    ("black-sword-hack", "Black Sword Hack"),
    ("mausritter", "Mausritter"),
    ("mothership", "Mothership"),
    ("death-in-space", "Death in Space"),
    ("stars-without-number", "Stars Without Number"),
    ("worlds-without-number", "Worlds Without Number"),
    ("cities-without-number", "Cities Without Number"),
    ("godbound", "Godbound"),
    ("shadow-of-the-demon-lord", "Shadow of the Demon Lord"),
    ("shadow-of-the-weird-wizard", "Shadow of the Weird Wizard"),
    ("zweihander", "Zweihänder Grim & Perilous RPG"),
    ("mythras", "Mythras"),
    ("openquest", "OpenQuest"),
    ("pendragon", "Pendragon"),
    ("ars-magica", "Ars Magica"),
    ("harnmaster", "HârnMaster"),
    ("rolemaster", "Rolemaster"),
    ("palladium-fantasy", "Palladium Fantasy Role-Playing Game"),
    ("rifts", "Rifts"),
    ("torg", "Torg"),
    ("castle-falkenstein", "Castle Falkenstein"),
    ("7th-sea", "7th Sea"),
    ("blue-rose", "Blue Rose"),
    ("romance-of-the-perilous-land", "Romance of the Perilous Land"),
    ("fabula-ultima", "Fabula Ultima"),
    ("break-rpg", "BREAK!!"),
    ("icon", "ICON"),
    ("lancer", "Lancer"),
    ("beam-saber", "Beam Saber"),
    ("salvage-union", "Salvage Union"),
    ("armour-astir", "Armour Astir: Advent"),
    ("blades-in-the-dark", "Blades in the Dark"),
    ("scum-and-villainy", "Scum and Villainy"),
    ("band-of-blades", "Band of Blades"),
    ("girl-by-moonlight", "Girl by Moonlight"),
    ("apocalypse-world", "Apocalypse World"),
    ("dungeon-world", "Dungeon World"),
    ("monsterhearts", "Monsterhearts"),
    ("masks-a-new-generation", "Masks: A New Generation"),
    ("urban-shadows", "Urban Shadows"),
    ("the-sprawl", "The Sprawl"),
    ("the-veil", "The Veil"),
    ("uncharted-worlds", "Uncharted Worlds"),
    ("monster-of-the-week", "Monster of the Week"),
    ("thirsty-sword-lesbians", "Thirsty Sword Lesbians"),
    ("pasiones", "Pasión de las Pasiones"),
    ("brindlewood-bay", "Brindlewood Bay"),
    ("the-between", "The Between"),
    ("bluebeards-bride", "Bluebeard's Bride"),
    ("cartel", "Cartel"),
    ("night-witches", "Night Witches"),
    ("sagas-of-the-icelanders", "Sagas of the Icelanders"),
    ("legacy-life-among-ruins", "Legacy: Life Among the Ruins"),
    ("root-rpg", "Root: The Roleplaying Game"),
    ("avatar-legends", "Avatar Legends: The Roleplaying Game"),
    ("ironsworn", "Ironsworn"),
    ("starforged", "Ironsworn: Starforged"),
    ("fellowship", "Fellowship"),
    ("dream-askew", "Dream Askew"),
    ("belonging-outside-belonging", "Belonging Outside Belonging"),
    ("fiasco", "Fiasco"),
    ("dread", "Dread"),
    ("ten-candles", "Ten Candles"),
    ("alice-is-missing", "Alice Is Missing"),
    ("microscope", "Microscope"),
    ("kingdom", "Kingdom"),
    ("follow", "Follow"),
    ("the-quiet-year", "The Quiet Year"),
    ("dialect", "Dialect"),
    ("i-m-notion", "I'm Sorry Did You Say Street Magic"),
    ("for-the-queen", "For the Queen"),
    ("lasers-and-feelings", "Lasers & Feelings"),
    ("honey-heist", "Honey Heist"),
    ("lady-blackbird", "Lady Blackbird"),
    ("2400", "2400"),
    ("risus", "Risus"),
    ("wushu", "Wushu"),
    ("freeform-universal", "Freeform Universal"),
    ("tiny-d6", "TinyD6"),
    ("index-card-rpg", "Index Card RPG"),
    ("quest-rpg", "Quest"),
    ("kids-on-bikes", "Kids on Bikes"),
    ("bubblegumshoe", "Bubblegumshoe"),
    ("gumshoe", "GUMSHOE"),
    ("trail-of-cthulhu", "Trail of Cthulhu"),
    ("nights-black-agents", "Night's Black Agents"),
    ("delta-green", "Delta Green"),
    ("unknown-armies", "Unknown Armies"),
    ("kult", "KULT"),
    ("chill", "Chill"),
    ("deadlands", "Deadlands"),
    ("all-flesh-must-be-eaten", "All Flesh Must Be Eaten"),
    ("hunter-the-reckoning", "Hunter: The Reckoning"),
    ("changeling-the-dreaming", "Changeling: The Dreaming"),
    ("wraith-the-oblivion", "Wraith: The Oblivion"),
    ("demon-the-fallen", "Demon: The Fallen"),
    ("promethean-the-created", "Promethean: The Created"),
    ("geist-the-sin-eaters", "Geist: The Sin-Eaters"),
    ("deviant-the-renegades", "Deviant: The Renegades"),
    ("eclipse-phase", "Eclipse Phase"),
    ("transhuman-space", "Transhuman Space"),
    ("blue-planet", "Blue Planet"),
    ("fading-suns", "Fading Suns"),
    ("alternity", "Alternity"),
    ("star-frontiers", "Star Frontiers"),
    ("space-master", "Space Master"),
    ("battletech-a-time-of-war", "BattleTech: A Time of War"),
    ("mechwarrior-destiny", "MechWarrior: Destiny"),
    ("heavy-gear", "Heavy Gear"),
    ("robotech-rpg", "Robotech: The Role-Playing Game"),
    ("macross-rpg", "The Macross Role-Playing Game"),
    ("serenity-rpg", "Serenity Role Playing Game"),
    ("firefly-rpg", "Firefly Role-Playing Game"),
    ("babylon-5-rpg", "Babylon 5 Roleplaying Game"),
    ("doctor-who-rpg", "Doctor Who: The Roleplaying Game"),
    ("smallville-rpg", "Smallville Roleplaying Game"),
    ("leverage-rpg", "Leverage: The Roleplaying Game"),
    ("james-bond-007", "James Bond 007"),
    ("top-secret", "Top Secret"),
    ("the-23rd-letter", "The 23rd Letter"),
    ("gangbusters", "Gangbusters"),
    ("boot-hill", "Boot Hill"),
    ("bushido", "Bushido"),
    ("oriental-heroes", "Oriental Heroes"),
    ("sengoku", "Sengoku"),
    ("qin-warring-states", "Qin: The Warring States"),
    ("legend-of-wulin", "Legend of the Wulin"),
    ("hearts-of-wulin", "Hearts of Wulin"),
    ("ronin-saga", "Ronin Saga"),
    ("ryuutama", "Ryuutama"),
    ("shinobigami", "Shinobigami"),
    ("tenra-bansho-zero", "Tenra Bansho Zero"),
    ("double-cross", "Double Cross"),
    ("sword-world", "Sword World RPG"),
    ("kamigakari", "Kamigakari: God Hunters"),
    ("golden-sky-stories", "Golden Sky Stories"),
    ("maid-rpg", "Maid: The Role-Playing Game"),
    ("tokyo-nova", "Tokyo NOVA"),
    ("nechronica", "Nechronica"),
    ("infinite-revolution", "Infinite Revolution"),
    ("the-dark-eye", "The Dark Eye"),
    ("midgard", "Midgard"),
    ("splittermond", "Splittermond"),
    ("hexxen-1733", "HeXXen 1733"),
    ("dungeonslayers", "Dungeonslayers"),
    ("arcane-codex", "Arcane Codex"),
    ("degenesis", "Degenesis"),
    ("private-eye", "Private Eye"),
    ("malmsturm", "Malmsturm"),
    ("nephilim", "Nephilim"),
    ("reve-de-dragon", "Rêve de Dragon"),
    ("in-nomine-satanis-magna-veritas", "In Nomine Satanis/Magna Veritas"),
    ("polaris-fr", "Polaris"),
    ("shaan", "Shaan"),
    ("crimes", "Crimes"),
    ("trudvang-chronicles", "Trudvang Chronicles"),
    ("drakar-och-demoner", "Drakar och Demoner"),
    ("lex-arcana", "Lex Arcana"),
    ("household", "Household"),
    ("not-the-end", "Not the End"),
    ("sine-requie", "Sine Requie"),
    ("brancalonia", "Brancalonia"),
    ("ultima-torcia", "L'Ultima Torcia"),
    ("anima-beyond-fantasy", "Anima: Beyond Fantasy"),
    ("aquelarre", "Aquelarre"),
    ("mutantes-en-la-sombra", "Mutantes en la Sombra"),
    ("la-puerta-de-ishtar", "La Puerta de Ishtar"),
    ("hitos", "Hitos"),
    ("tormenta20", "Tormenta20"),
    ("3det", "3D&T"),
    ("tagmar", "Tagmar"),
    ("desafio-dos-bandeirantes", "O Desafio dos Bandeirantes"),
    ("old-dragon", "Old Dragon"),
    ("terra-devastada", "Terra Devastada"),
    ("wolsung", "Wolsung"),
    ("neuroshima", "Neuroshima"),
    ("dzikie-pola", "Dzikie Pola"),
    ("crystals-of-time", "Kryształy Czasu"),
    ("draci-doupe", "Dračí doupě"),
    ("jeskyne-a-draci", "Jeskyně a draci"),
    ("astral", "Astral"),
    ("praedor", "Praedor"),
    ("stalker-rpg", "Stalker: The SciFi Roleplaying Game"),
    ("miseries-and-misfortunes", "Miseries & Misfortunes"),
    ("empire-of-the-petal-throne", "Empire of the Petal Throne"),
    ("chivalry-and-sorcery", "Chivalry & Sorcery"),
    ("tunnels-and-trolls", "Tunnels & Trolls"),
    ("metamorphosis-alpha", "Metamorphosis Alpha"),
    ("gamma-world", "Gamma World"),
    ("villains-and-vigilantes", "Villains and Vigilantes"),
    ("champions", "Champions"),
    ("dc-heroes", "DC Heroes"),
    ("marvel-super-heroes", "Marvel Super Heroes"),
    ("toon", "Toon"),
    ("paranoia", "Paranoia"),
    ("over-the-edge", "Over the Edge"),
    ("everway", "Everway"),
    ("amber-diceless", "Amber Diceless Roleplaying Game"),
    ("nobilis", "Nobilis"),
    ("continuum", "C°ntinuum: Roleplaying in the Yet"),
    ("a-state", "a|state"),
    ("mechanical-dream", "Mechanical Dream"),
    ("tribe-8", "Tribe 8"),
    ("hol", "HoL"),
]

EDITIONS = [
    ("dnd-5e", "Dungeons & Dragons Fifth Edition", "dungeons-and-dragons", 2014),
    ("dnd-4e", "Dungeons & Dragons Fourth Edition", "dungeons-and-dragons", 2008),
    ("dnd-3-5", "Dungeons & Dragons v3.5", "dungeons-and-dragons", 2003),
    ("adnd-2e", "Advanced Dungeons & Dragons Second Edition", "dungeons-and-dragons", 1989),
    ("pathfinder-1e", "Pathfinder Roleplaying Game First Edition", "pathfinder", 2009),
    ("pathfinder-2e", "Pathfinder Roleplaying Game Second Edition", "pathfinder", 2019),
    ("call-of-cthulhu-7e", "Call of Cthulhu Seventh Edition", "call-of-cthulhu", 2014),
    ("mongoose-traveller-2e", "Mongoose Traveller Second Edition", "traveller", 2016),
    ("vampire-the-masquerade-5e", "Vampire: The Masquerade Fifth Edition", "vampire-the-masquerade", 2018),
    ("shadowrun-6e", "Shadowrun Sixth World", "shadowrun", 2019),
    ("warhammer-fantasy-roleplay-4e", "Warhammer Fantasy Roleplay Fourth Edition", "warhammer-fantasy-roleplay", 2018),
    ("savage-worlds-adventure-edition", "Savage Worlds Adventure Edition", "savage-worlds", 2018),
    ("runequest-roleplaying-in-glorantha", "RuneQuest: Roleplaying in Glorantha", "runequest", 2018),
    ("cyberpunk-red", "Cyberpunk RED", "cyberpunk", 2020),
    ("kult-divinity-lost", "KULT: Divinity Lost", "kult", 2018),
    ("dragonbane", "Dragonbane", "drakar-och-demoner", 2023),
]

BASIC_METADATA = {
    "daggerheart": ("Darrington Press", 2025, "Fantasy role-playing game centered on heroic adventures and collaborative storytelling."),
    "draw-steel": ("MCDM Productions", 2025, "Heroic fantasy role-playing game designed around tactical, cinematic encounters."),
    "coyote-and-crow": ("Coyote & Crow LLC", 2021, "Science-fantasy role-playing game set in an uncolonized alternate future of the Americas."),
    "wanderhome": ("Possum Creek Games", 2021, "Pastoral fantasy role-playing game about traveling animal-folk and the places they visit."),
    "thousand-year-old-vampire": ("Tim Hutchings", 2020, "Solo journaling role-playing game about memory and an immortal vampire's long existence."),
    "kult": ("Target Games", 1991, "Contemporary horror role-playing game about a hidden reality behind the everyday world."),
}

ORIGINAL_NAMES = {
    "the-dark-eye": "Das Schwarze Auge",
}

ALIASES = [
    ("the-dark-eye", "L'Œil noir", "fr"),
]

DETAILS = {
    "dungeons-and-dragons": ("Wizards of the Coast", 1974, "Fantasy role-playing game built around adventuring parties and class-based characters.", "https://dnd.wizards.com/", "fantasy"),
    "pathfinder": ("Paizo", 2009, "Fantasy adventure role-playing game with detailed character-building options.", "https://paizo.com/pathfinder", "fantasy"),
    "call-of-cthulhu": ("Chaosium", 1981, "Investigative horror role-playing game inspired by the Cthulhu Mythos.", "https://www.chaosium.com/call-of-cthulhu-rpg/", "horror"),
    "traveller": ("Game Designers' Workshop", 1977, "Science-fiction role-playing game focused on interstellar travel and varied careers.", "https://www.mongoosepublishing.com/collections/traveller-rpgs", "science-fiction"),
    "shadowrun": ("Catalyst Game Labs", 1989, "Cyberpunk fantasy role-playing game combining magic, technology, and corporate intrigue.", "https://www.shadowrunsixthworld.com/", "cyberpunk"),
    "cyberpunk": ("R. Talsorian Games", 1988, "Near-future role-playing game about dangerous lives in a corporate dystopia.", "https://rtalsoriangames.com/cyberpunk/", "cyberpunk"),
    "vampire-the-masquerade": ("White Wolf Publishing", 1991, "Personal-horror role-playing game about vampires navigating secret societies.", "https://www.paradoxinteractive.com/games/world-of-darkness/about", "horror"),
    "savage-worlds": ("Pinnacle Entertainment Group", 2003, "Multi-genre role-playing rules designed for fast action and flexible settings.", "https://peginc.com/savage-settings/savage-worlds/", "generic"),
    "fate": ("Evil Hat Productions", 2003, "Narrative role-playing system centered on descriptive aspects and consequential choices.", "https://fate-srd.com/", "generic"),
    "runequest": ("Chaosium", 1978, "Fantasy role-playing game known for skill-based characters and the world of Glorantha.", "https://www.chaosium.com/runequest-rpg/", "fantasy"),
    "warhammer-fantasy-roleplay": ("Games Workshop", 1986, "Dark fantasy role-playing game set in the perilous Old World.", "https://cubicle7games.com/our-games/warhammer-fantasy-roleplay", "fantasy"),
    "blades-in-the-dark": ("One Seven Design", 2017, "Narrative role-playing game about a criminal crew operating in a haunted industrial city.", "https://bladesinthedark.com/", "crime"),
    "apocalypse-world": ("Lumpley Games", 2010, "Post-apocalyptic role-playing game whose rules drive volatile relationships and hard choices.", "https://lumpley.games/apocalypseworld/", "post-apocalyptic"),
    "mork-borg": ("Free League Publishing", 2020, "Rules-light doom-metal fantasy role-playing game about a dying world.", "https://morkborg.com/", "fantasy"),
}

WIKIPEDIA = {
    "dungeons-and-dragons": "Dungeons & Dragons",
    "pathfinder": "Pathfinder Roleplaying Game",
    "call-of-cthulhu": "Call of Cthulhu (role-playing game)",
    "warhammer-fantasy-roleplay": "Warhammer Fantasy Roleplay",
    "shadowrun": "Shadowrun",
    "cyberpunk": "Cyberpunk (role-playing game)",
    "traveller": "Traveller (role-playing game)",
    "vampire-the-masquerade": "Vampire: The Masquerade",
    "savage-worlds": "Savage Worlds",
    "fate": "Fate (role-playing game system)",
    "runequest": "RuneQuest",
    "blades-in-the-dark": "Blades in the Dark",
    "apocalypse-world": "Apocalypse World",
}

ORIGINAL_LANGUAGES = {
    "the-dark-eye": "de", "midgard": "de", "splittermond": "de", "hexxen-1733": "de",
    "dungeonslayers": "de", "arcane-codex": "de", "degenesis": "de", "private-eye": "de",
    "malmsturm": "de", "nephilim": "fr", "reve-de-dragon": "fr",
    "in-nomine-satanis-magna-veritas": "fr", "polaris-fr": "fr", "shaan": "fr", "crimes": "fr",
    "drakar-och-demoner": "sv", "trudvang-chronicles": "sv", "kult": "sv",
    "lex-arcana": "it", "household": "it", "not-the-end": "it", "sine-requie": "it",
    "brancalonia": "it", "ultima-torcia": "it", "aquelarre": "es", "mutantes-en-la-sombra": "es",
    "la-puerta-de-ishtar": "es", "hitos": "es", "tormenta20": "pt", "3det": "pt",
    "tagmar": "pt", "desafio-dos-bandeirantes": "pt", "old-dragon": "pt", "terra-devastada": "pt",
    "wolsung": "pl", "neuroshima": "pl", "dzikie-pola": "pl", "crystals-of-time": "pl",
    "draci-doupe": "cs", "jeskyne-a-draci": "cs", "praedor": "fi", "stalker-rpg": "fi",
    "ryuutama": "ja", "shinobigami": "ja", "tenra-bansho-zero": "ja", "double-cross": "ja",
    "sword-world": "ja", "kamigakari": "ja", "golden-sky-stories": "ja", "maid-rpg": "ja",
    "tokyo-nova": "ja", "nechronica": "ja",
}


def seed_catalog(apps, schema_editor):
    RPGSystem = apps.get_model("rpgs", "RPGSystem")
    Genre = apps.get_model("rpgs", "Genre")
    Language = apps.get_model("rpgs", "CatalogLanguage")
    Availability = apps.get_model("rpgs", "LanguageAvailability")
    Alias = apps.get_model("rpgs", "RPGAlias")
    Link = apps.get_model("rpgs", "RPGLink")
    Mapping = apps.get_model("rpgs", "WikipediaArticleMapping")

    family_ranks = {slug: position * 100 for position, (slug, _name) in enumerate(FAMILIES, start=1)}
    for slug, name in FAMILIES:
        values = DETAILS.get(slug)
        defaults = {
            "name": name,
            "kind": "family",
            "lifecycle_status": "unknown",
            "original_name": ORIGINAL_NAMES.get(slug, ""),
            "curated_rank": family_ranks[slug],
        }
        if values:
            publisher, year, summary, official_url, _genre = values
            defaults.update(
                publisher=publisher,
                first_release_year=year,
                summary=summary,
                official_url=official_url,
            )
        elif slug in BASIC_METADATA:
            publisher, year, summary = BASIC_METADATA[slug]
            defaults.update(publisher=publisher, first_release_year=year, summary=summary)
        RPGSystem.objects.get_or_create(slug=slug, defaults=defaults)
    systems = {item.slug: item for item in RPGSystem.objects.filter(slug__in=[row[0] for row in FAMILIES])}

    edition_positions = {}
    for slug, name, parent, year in EDITIONS:
        edition_positions[parent] = edition_positions.get(parent, 0) + 1
        RPGSystem.objects.get_or_create(
            slug=slug,
            defaults={
                "name": name,
                "kind": "edition",
                "parent": systems[parent],
                "first_release_year": year,
                "lifecycle_status": "unknown",
                "curated_rank": family_ranks[parent] + edition_positions[parent],
            },
        )

    through = RPGSystem.genres.through
    genres = {item.slug: item for item in Genre.objects.all()}
    through.objects.bulk_create(
        [
            through(rpgsystem_id=systems[slug].pk, genre_id=genres[values[4]].pk)
            for slug, values in DETAILS.items()
        ],
        ignore_conflicts=True,
    )

    languages = {item.code: item for item in Language.objects.all()}
    availability = []
    for slug in set(DETAILS) | (set(BASIC_METADATA) - {"kult"}):
        availability.append(Availability(system=systems[slug], language=languages["en"], status="original"))
    for slug, code in ORIGINAL_LANGUAGES.items():
        availability.append(Availability(system=systems[slug], language=languages[code], status="original"))
    Availability.objects.bulk_create(availability, ignore_conflicts=True)

    Alias.objects.bulk_create(
        [
            Alias(system=systems[slug], name=name, language_code=language_code)
            for slug, name, language_code in ALIASES
        ],
        ignore_conflicts=True,
    )

    Link.objects.bulk_create([
        Link(system=systems[slug], kind="official", label="Official website", url=values[3])
        for slug, values in DETAILS.items()
    ], ignore_conflicts=True)
    Mapping.objects.bulk_create([
        Mapping(system=systems[slug], language_code="en", title=title, is_approved=True)
        for slug, title in WIKIPEDIA.items()
    ], ignore_conflicts=True)


def preserve_catalog_on_reverse(apps, schema_editor):
    # Seed migration state can be rolled back while catalog rows are referenced
    # by user-owned records. Retaining the rows avoids violating PROTECT or
    # silently deleting shared user data. Physical cleanup is a separate,
    # explicit operation; the forward operation is idempotent on reapplication.
    pass


class Migration(migrations.Migration):
    dependencies = [("rpgs", "0002_seed_reference_data")]
    operations = [migrations.RunPython(seed_catalog, preserve_catalog_on_reverse)]
