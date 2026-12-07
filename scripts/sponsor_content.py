"""Load sponsor chat knowledge + showcase products into Firestore.

Content comes from the sponsor's own public website (etchedmemories.net, read
2026-12-07). Re-running is safe: knowledge docs with the same title are
replaced and the product list is overwritten. Edit afterwards in /admin.

    python scripts/sponsor_content.py etched-memories
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import db  # noqa: E402
import sponsors  # noqa: E402

WP = "https://etchedmemories.net/wp-content/uploads/"
P = "https://etchedmemories.net/product/"

CONTENT = {
    "etched-memories": {
        "details": {
            "email": "etched.memories53@gmail.com",
            "phone": "+1 630-642-0786",
        },
        "knowledge": [
            ("About Etched Memories", """\
Etched Memories LLC is a full-service printing and engraving business, in business since 2024.
Address: 217 Walker Dr, Bolingbrook, IL 60440 (USA).
Website: https://etchedmemories.net (online shop: https://etchedmemories.net/shop/)
Email: etched.memories53@gmail.com
Phone (business, orders and support): 630-642-0786
Instagram: https://www.instagram.com/etchedmemories53/  Facebook: https://www.facebook.com/etched.memories.2025/
Google rating: "Excellent", based on 17 Google reviews.

What we do: custom apparel (t-shirts, hats, embroidery), promotional products, personalised gifts, business printing (postcards, envelopes, stickers, product labels), awards and plaques, and laser engraving (drinkware, wallets, plaques).
We handle everything from a single custom gift to bulk corporate orders, with the same care. Good fits: personalised gifts, wedding and event favours, corporate gifts, team/branded apparel, awards and recognition.

How ordering works:
1. Share your design, logo or idea (or order from the online shop).
2. Our team reviews it.
3. We prepare a proof for your approval before production.
4. We print / engrave / customise.
5. Your order is ready for pickup or delivery.
For anything custom or bulk, use "Request a Quote" on the website (https://etchedmemories.net/contact/): it asks for product type (T-shirt, mugs, plaques, trophy, metal key rings, bottles/tumblers, other), quantity, required-by date, optional budget, and a link to your design (Google Drive, Dropbox, WeTransfer or Canva).

Artwork for printed products: upload JPG, PNG or PDF up to 2 MB; at least 1500x1500 px is recommended for best print quality.
Engraved items: you supply the engraving message; please double-check spellings, as we engrave exactly what is submitted.

Not published yet - do NOT guess these; offer to have the team get in touch instead: exact turnaround times / rush availability, shipping rates and delivery areas, pickup hours, return/refund policy, payment methods, bulk pricing.
"""),
            ("Products and prices (from the online shop)", """\
Prices as listed on etchedmemories.net (USD). Personalisation is included unless stated. Prices can change; the website is the final word.

Engraving
- Wooden Engraved Plaques - $30.00. Colours: black, brown, maroon. Sizes: 6x10, 8x10. Precision laser engraving of names, logos and personalised messages. Fonts: Classic Serif, Modern Sans, Script, Bold Block, Elegant Calligraphy. https://etchedmemories.net/product/wooden-engraved-plaques/
- Customized Wine Glasses - $19.99. Finishes: clear, frosted, etched, coloured tint, metallic. Names, dates or messages on each glass. https://etchedmemories.net/product/customized-wine-glasses/
- Drinkware (engraved) - on sale $20.00 (was $25.00). https://etchedmemories.net/product/drinkware/
- Customized / Personalized Wallets (men and women) - $14.99 standard, up to $19.99 large. Colours: black, brown, navy, gray, burgundy. Initials or a special message. https://etchedmemories.net/product/customized-personalized-wallets-for-men-and-women/
- Awards - from $35.00 (featured on the home page).

Apparel and embroidery
- Customized Baseball Hats - $14.99. Cotton twill, adjustable strap, one size. Colours: classic navy, matte black, forest green, stone gray, burgundy. https://etchedmemories.net/product/customized-baseball-hats/
- Personalized / Customized Embroidered Fleece - $29.99. Colours: black, gray, white. https://etchedmemories.net/product/personalized-customized-embroidered-fleece/
- Graphic Tee Collection - on sale $15.00 (was $20.00). Designs: Good Vibes, Stay Wild, Take a Hike, Space Explorer. https://etchedmemories.net/product/printed-maroon-tshirt/
- Printed t-shirt with your design - from $15.00.

Mugs
- Printed mug - from $10.00 (home page offer).
- Customized Mug - $15.00. Personalised Mug - $15.00.
- American Holidays Personalized Mug - $15.00 (designs: Eagle, Freedom Clause, Land of The Free, MLK Dreams, MLK Matters, Remembering The Brave, USA 1776).
- Father's Day Coffee Mug - on sale $16.00 (was $19.00). Valentine's Day Special Mug - $18.00.

Business printing
- Custom Printed Postcards (premium cardstock, single or double-sided) - $20.00 to $70.00 depending on options. Sizes 4x6, 5x7 or custom; quantities 100 to 500+; paper 80#, 100#, 120#. https://etchedmemories.net/product/custom-printed-postcards-premium-cardstock-single-or-double-sided/
- Branded envelopes, custom stickers and product labels - quote on request.

Not in the shop but available on request (via Request a Quote): trophies, metal key rings, bottles and tumblers, other custom items.
"""),
        ],
        "products": [
            ("Wooden Engraved Plaques", "$30.00", "2026/02/ChatGPT-Image-Feb-25-2026-04_10_25-PM-300x300.png", "wooden-engraved-plaques/", "Laser-engraved names, logos & messages"),
            ("Customized Wine Glasses", "$19.99", "2026/08/clear-1-300x300.png", "customized-wine-glasses/", "Clear, frosted, tinted or metallic"),
            ("Personalized Wallets", "$14.99 – $19.99", "2026/08/brown-1-2-300x300.png", "customized-personalized-wallets-for-men-and-women/", "Engraved initials · 5 colours"),
            ("Customized Baseball Hats", "$14.99", "2026/08/classicnavy-1-300x300.jpg", "customized-baseball-hats/", "Cotton twill · adjustable"),
            ("Embroidered Fleece", "$29.99", "2026/11/color-1-300x300.jpg", "personalized-customized-embroidered-fleece/", "Black, gray or white"),
            ("Graphic Tee Collection", "$15.00", "2026/03/ChatGPT-Image-Mar-3-2026-09_48_57-AM-300x300.png", "printed-maroon-tshirt/", "On sale (was $20)"),
            ("Engraved Drinkware", "$20.00", "2026/02/Screenshot-2026-02-26-at-3.38.48-PM-300x300.webp", "drinkware/", "On sale (was $25)"),
            ("Father's Day Coffee Mug", "$16.00", "2025/10/father-day-3-300x300.jpg", "fathers-day-coffee-mug/", "On sale (was $19)"),
        ],
    },
}


def load(sponsor_id: str) -> None:
    c = CONTENT[sponsor_id]
    if not sponsors.get(sponsor_id, include_inactive=True):
        sys.exit(f"Sponsor {sponsor_id!r} not found - run the seed first.")
    sponsors.update(sponsor_id, c["details"])
    titles = {t for t, _ in c["knowledge"]}
    for k in sponsors.list_knowledge(sponsor_id):
        if k.get("title") in titles:
            sponsors.delete_knowledge(sponsor_id, k["id"])
    for title, text in c["knowledge"]:
        sponsors.add_knowledge(sponsor_id, title, text, "text", "scripts/sponsor_content.py")
    products = [{"id": f"p{i}", "name": n, "price": pr, "image_url": WP + img, "url": P + url, "note": note}
                for i, (n, pr, img, url, note) in enumerate(c["products"], 1)]
    sponsors._save_products(sponsor_id, products)
    print(f"{sponsor_id}: {len(c['knowledge'])} knowledge docs, {len(products)} products, details updated "
          f"(database: {os.environ.get('FIRESTORE_DATABASE') or '(default)'})")


if __name__ == "__main__":
    for sid in sys.argv[1:] or ["etched-memories"]:
        load(sid)
