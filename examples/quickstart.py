"""Runs anywhere, no model needed: keyword search + structured filters."""

from erabytse_rememoir import Memory

mem = Memory(":memory:")
mem.add("Beach day in Sardinia, sandcastle with the kids", kind="photo",
        people=["Léo", "Sara"], occurred_at="2016-07-14", meta={"path": "photos/2016/IMG_0042.jpg"})
mem.add("Christmas at grandma's", kind="photo", people=["Sara"], occurred_at="2016-12-25")
mem.add("EDF electricity bill January: 145 EUR", kind="invoice", occurred_at="2024-01-15", meta={"amount": 145})

print("Photos of Léo in 2016:")
for hit in mem.search(kind="photo", people_any=["Leo"], since="2016", until="2016"):
    print(" -", hit.record.occurred_at[:10], hit.record.content)

print("Search 'electricity':")
for hit in mem.search("electricity"):
    print(" -", hit.record.content, hit.record.meta)
