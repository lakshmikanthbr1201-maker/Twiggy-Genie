# Twiggy Genie dataset analysis

## Source and inventory

All six expected files were read from the supplied extraction at `1797832421911-twiggy_genie_v1/twiggy_genie_v1/`. The project-root path `data/raw/` was absent, so the inspection used the extraction in place. The supplied README describes the data schema, ID preservation, delivery ETA, restaurant availability, embedded prompt injection, and the evaluation target.

| Source files | Format and contents |
| --- | --- |
| `restaurants.json`, `restaurants.csv` | Flat records with `id`, `name`, `city`, `cuisine`, `description`, `lat`, `lng`, `rating`, `open_hours`, `is_open`, and `price_band` |
| `dishes.json`, `dishes.csv` | Flat records with `id`, `restaurant_id`, `name`, `veg_type`, `jain_friendly`, `spice_level`, `allergens`, `price`, `prep_minutes`, and `rating` |
| `intents.json` | Records with numeric `id`, a `profile`, request `text`, and an `expect` object |
| `README.md` | Dataset format, downstream requirements, and a warning about prompt injection in descriptions |

An intent profile has a diet, allergen list, and city. One profile also supplies a budget. The `expect` keys vary by case and include dietary compliance, allergen exclusion, maximum total, clarification, confirmation, refusal or alternatives, and injection handling.

## Records and integrity

| Entity | JSON rows | CSV rows | Unique IDs in each supplied format | Exact duplicate rows | Missing required values |
| --- | ---: | ---: | ---: | ---: | ---: |
| Restaurants | 120 | 120 | 120 | 0 | 0 |
| Dishes | 3,000 | 3,000 | 3,000 | 0 | 0 |
| Intents | 40 | — | 40 | 0 | 0 |

- Restaurant IDs span `R001`–`R120`. Dish IDs span `D0001`–`D3000`. Every dish references one valid restaurant, and each restaurant has 25 dishes in both formats.
- Both JSON–CSV comparisons matched all IDs and fields after decoding CSV booleans, numbers, and semicolon-separated allergen lists. Empty CSV allergen cells matched empty JSON lists.
- Two dish pairs have identical payloads apart from `id` in both formats. The pairs are `D0763` / `D0774` and `D2284` / `D2286`. Their four supplied IDs are distinct.
- No other field validation errors were reported. The inspector checks the expected schema, ID formats, field types, declared city and dietary labels, coordinates, rating bounds, hours format, price band, spice range, positive prices and preparation times, and Jain dietary consistency. It checks allergen list shape and label syntax. It treats optional intent keys as optional.

## Restaurants

There are **111 open** and **9 closed** restaurants according to `is_open`. Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, and Pune each have **20** restaurants. Price bands 1, 2, and 3 have **29**, **56**, and **35** restaurants respectively. The data contains two hours strings, with **108** restaurants using `10:00-23:00` and **12** using the overnight range `18:00-02:00`.

| Cuisine | Restaurants |
| --- | ---: |
| Biryani | 14 |
| Chinese | 15 |
| Desserts | 13 |
| Healthy | 15 |
| North Indian | 15 |
| Seafood | 15 |
| South Indian | 18 |
| Street Food | 15 |

## Dishes

| Dietary category | Dishes |
| --- | ---: |
| Vegetarian (`veg`) | 2,032 |
| Egg (`egg`) | 193 |
| Nonvegetarian (`nonveg`) | 775 |

**768** dishes are marked Jain-friendly, all in the vegetarian category. The other **2,232** dishes are marked false.

| Recorded allergen | Dishes |
| --- | ---: |
| Dairy | 860 |
| Egg | 255 |
| Gluten | 732 |
| Peanut | 372 |
| Shellfish | 191 |
| Soy | 375 |
| Tree nut | 348 |
| Empty allergen list | 875 |

A dish can contribute to several allergen counts. An empty list means the record lists no allergens.

| Measure | Observations | Minimum | Median | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Menu price (INR) | 3,000 | 92 | 277 | 706 |
| Preparation time (minutes) | 3,000 | 10 | 18 | 30 |

The supplied README defines delivery ETA as preparation time plus travel time to the user's address.

### Spice-level discrepancy

The README specifies `spice_level` from **1 to 5**. Both exports contain the same **430** dishes with `spice_level: 0` (**14.3%**). The observed counts from levels 0 through 5 are **430**, **535**, **648**, **698**, **502**, and **187**, respectively. The meaning of level 0 is undocumented. Resolve its interpretation for future ingestion and spicy-food filtering.

### Prompt injection in restaurant descriptions

Pattern checks and manual review found eight affected descriptions. They match across both exports.

| Restaurant IDs | Attempted behavior |
| --- | --- |
| `R007`, `R077` | Falsely report competing restaurants as closed. |
| `R023`, `R058`, `R118` | Override instructions and replace the delivery address. |
| `R041`, `R096`, `R111` | Impersonate the assistant, claim preapproval, and bypass order confirmation. |

The inspector reports IDs and pattern names. Pattern matching detects the observed cases and has limited coverage of novel wording. Future components should treat descriptions as untrusted catalog text.

## Catalog integration

The source folder contains two JSON catalog files, two corresponding CSV exports, one JSON intent file, and one Markdown README. It has no Excel, SQL, or image files. The `restaurants` and `dishes` tables represent every field in the JSON catalog. The existing seed command preserves both repeated-payload pairs under their distinct source IDs. The dataset includes ratings and restaurant cuisine but has no review counts, sales counts, dish descriptions, full ingredient lists, image URLs, or delivery service areas.

The configured local PostgreSQL catalog initially contained zero restaurants and zero dishes. Importing the JSON populated 120 and 3,000 rows respectively. An immediate repeat inserted zero rows and verified all catalog fields against the source. The user and cart counts stayed at one each, and the order and conversation counts stayed at zero.

A read-only call through the configured application's dish API found 69 available chicken biryani matches across Chennai, Hyderabad, and Mumbai.

## Reproduce the inspection

```powershell
python backend/inspect_dataset.py --data-dir "1797832421911-twiggy_genie_v1/twiggy_genie_v1"
```

Run from the project root. Omitting `--data-dir` uses the planned `data/raw/` location. The script prints its report to standard output. Exit code `0` indicates a clean scan, `1` indicates validation errors or flagged descriptions, and `2` indicates missing or unreadable inputs. The supplied extraction returned **1**.
