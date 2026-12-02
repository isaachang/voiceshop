# Data preprocessing & indexing

## Source
Amazon Product Dataset 2020 — PromptCloud sample on Kaggle (`promptcloud/amazon-product-dataset-2020`),
10,002 products scraped in January 2020. Download: `make data` (public download, no login).

## What the raw data actually contains (profiling)
| Column | Missing | Note |
|---|---|---|
| Product Name, Product Url, Image | 0% | |
| Category | 8% | `A | B | C` paths. **Toys & Games 66.6%**, Home & Kitchen 7.1%, Clothing 6.3%, Sports 5.4%, Baby 2.1%; Health & Household only 23 items |
| Selling Price | 1% | messy: ranges `$14.99 - $42.34`, split cents `$ 19 99`, CSS junk, literal `Total price:` |
| About Product | 3% | ` | `-separated feature bullets |
| Product Specification | 16% | `Key:Value|…`, contains **ASIN** and manufacturer age |
| Brand Name, Asin, Ingredients, Stock, List Price, Product Description | **100%** | empty in this sample |
| Ratings / reviews | — | **not present at all** |

Consequences: the "household cleaning" slice suggested by the brief is not viable (only ~23 items), so the full
catalog is indexed (10k fits easily) and the demo focuses on toys, kids, home and gifts. Cleaning-product
requests become a deliberate **missing-product** test case.

## `src/voiceshop/data/preprocess.py` → `data/processed/products.parquet`
| Field | How |
|---|---|
| `id`, `doc_id` | Uniq Id; `doc_id = amz2020-<first 10 hex>` (citation key) |
| `sku` | ASIN parsed from Product Specification (83.7% coverage) |
| `title`, `features`, `description` | cleaned (boilerplate like "Make sure this fits…" removed) |
| `brand`, `brand_source` | `From <Brand>` phrase, else frequent title prefix (≥3 products), else first capitalized word (95.1%) |
| `category`, `top_category`, `sub_category` | split category path |
| `price`, `price_max`, `price_is_range` | robust parser (ranges keep min/max; junk → null) (98.4%) |
| `rating` | always null; never fabricated |
| `ingredients` (= materials) | keyword vocabulary, accepted only in the title or in a material context ("made of", "solid", "fabric"…) |
| `eco_claims` | eco-friendly, non-toxic, BPA-free, recycled, organic, natural wood, FSC… |
| `safety_flags` | choking_hazard / small parts, not_under_3, battery, magnets, adult_supervision |
| `age_min_years`, `age_text` | from manufacturer recommended age (59.7%) |
| `unit_count`, `price_per_unit`, `ounces`, `price_per_oz` | unit normalization for fair comparison ("pack of 20", "12 oz") |

## Index — `src/voiceshop/data/build_index.py`
- **Embedded text** = title + brand + category + feature bullets + materials + eco claims + age + description snippet
  (no reviews exist in this dataset).
- **Dense**: `BAAI/bge-small-en-v1.5` via fastembed (ONNX, CPU), L2-normalized, FAISS `IndexFlatIP` (cosine), 384-d.
- **Sparse**: BM25Okapi over the same text.

## Retrieval — `src/voiceshop/retrieval/hybrid.py`
1. Dense top-150 + BM25 top-150 → **Reciprocal Rank Fusion** (k=60).
2. **Metadata filters**: max/min price, category, brand (fuzzy), materials, eco_required, child age, safety-flag exclusion.
   Rejections are counted per filter (`diagnostics.rejected_by_filter`) and shown in the UI.
3. **Cross-encoder rerank** (`Xenova/ms-marco-MiniLM-L-6-v2`) of the top ~25 with the full query.
4. **Relevance gate**: the same cross-encoder scores the top-k against `match_query` (the core product type,
   without materials, eco words, vague quality words, age or allergy phrases). Each product is scored in two views,
   title + category path (primary) and title + features: `max(cat, mean(cat, feat))`, or `feat` when the product
   has no category. Strong ≥ 2, partial 0–2, none < 0 → "not in catalog". (Evaluation, Failure 9.)
Latency ≈ 0.1 s per query on a laptop CPU.
