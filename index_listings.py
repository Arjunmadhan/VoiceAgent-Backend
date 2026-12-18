from collections import Counter

from doorline.database import database_pool, query
from doorline.services.listing_search import index_listing

if __name__ == "__main__":
    with database_pool():
        rows = query("select id from listings where published order by id")
        results = Counter(index_listing(row["id"]) for row in rows)
    print(f"Indexed: {results['indexed']}. Already current: {results['unchanged']}. Unavailable: {results['unavailable']}.")
