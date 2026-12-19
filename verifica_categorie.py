"""Stampa il nome delle categorie di eBay Italia usate dalla modalita' scoperta."""
import json, os, urllib.request
from bot import token_ebay, http

IDS = ["9355", "139971", "112529", "27386", "175672", "171485", "178893", "111422"]
token = token_ebay(os.environ["EBAY_CLIENT_ID"].strip(), os.environ["EBAY_CLIENT_SECRET"].strip())
h = {"Authorization": f"Bearer {token}"}
alb = http("https://api.ebay.com/commerce/taxonomy/v1/get_default_category_tree_id?marketplace_id=EBAY_IT", headers=h)
tree = alb["categoryTreeId"]
print("albero", tree)
for cid in IDS:
    try:
        r = http(f"https://api.ebay.com/commerce/taxonomy/v1/category_tree/{tree}/get_category_subtree?category_id={cid}", headers=h)
        n = r["categorySubtreeNode"]
        print(cid, "=", n["category"]["categoryName"], "| figli:", ", ".join(c["category"]["categoryName"] + " " + c["category"]["categoryId"] for c in n.get("childCategoryTreeNodes", [])[:12]))
    except Exception as e:
        print(cid, "ERRORE", e)
