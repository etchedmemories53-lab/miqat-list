"""Load sponsor chat knowledge + showcase products into Firestore.

Content comes from each sponsor's public website plus their own business app's
records (past orders/bookings, aggregated: no customer data), read 2026-12-07. Re-running is safe: knowledge docs with the same title are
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
            "tagline": "Ramadan Silats · Shitabi gifts · Majalis decoration | Engraving · Sublimation · UV Printing · Embroidery",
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
Community and occasion orders: Ramadan Silats, Shitabi gifts, and Majalis decoration - personalised and made to order for the occasion. Prices depend on the items and quantity: offer to have the team send options and a quote.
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
            ("Typical pricing for custom and bulk orders", """\
Typical prices from Etched Memories' recent custom orders (June-December 2026). These are guides, not quotes: the final price depends on the item, size, design and quantity, and the team confirms it with a proof before production. Always say "typically" or "around", and offer to have the team send an exact quote.

Bigger quantities cost less per piece.

Engraving (on our items or items you bring)
- Single or few pieces: typically $10-25 each; large or detailed pieces $40-75.
- 10-20 pieces: typically $8-14 each.
- 20-100+ pieces (e.g. event favours, name plates): typically $1.50-10 each depending on size.
- Name plates (bulk): around $5 each. Small metal/aluminium plates: $15-45 depending on size.
- Engraved cutting boards: around $70. Custom engraved sign with installation: quoted per job (one past job ~$550).

Plaques and awards
- Wooden plaques: typically $18-30 each (7x9 around $20; teardrop "Alhamdolillah/Shukranillah" plaque around $27). Large/premium plaques up to ~$120.
- Crystal/acrylic awards (4x6): around $35 each.

Drinkware and mugs
- 11oz printed mugs: $5-8 each for 15+ pieces; around $12 each for small quantities.
- 15oz mugs: around $11 each (bulk).
- 12oz drinkware: around $8 each for 100 pieces; 20oz tumblers around $15 each.
- Shot glasses, koozies: around $1.50 each in bulk (100 / 30 pieces).

Apparel
- Printed t-shirts: around $12 each for 20+ shirts; $15-18 each for small quantities (S-XL). 2XL-3XL cost more: $15-30.
- Polo shirts: $24-30 each (personalised).
- Hats: $7-10 each in bulk (15-30 pieces); $14.99 single (shop price).
- Bags with custom print: around $20 each.

Printing
- UV printing: around $5 per item in bulk.
- Vinyl stickers: around $1.50 each (bulk). DTF transfers: around $3 each.
- Yard signs: around $12 each (bulk).

Extra charges that may apply
- Setup charge for custom designs: usually $10-25 per order.
- Design work (we create the artwork): around $30.
- Delivery: around $10-17 locally. Pickup is also an option.
- Sales tax may be added.

Turnaround (from past orders)
- Many simple orders are ready the same or next day.
- About half of orders are ready within 4 days, and most within 10 days.
- Large or complex jobs (big apparel runs, signs, awards) can take 2-4 weeks.
- Rush orders have been accommodated - ask the team.
For a firm date, the team confirms when you order.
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


CS = "https://www.colorfulsmiles.org/contact/"

CONTENT["colorful-smiles"] = {
    "details": {
        "email": "colorful.smiles53@gmail.com",
        "website_url": "https://www.colorfulsmiles.org",
        "tagline": "Bridal henna · Paint parties · Henna workshops | Face painting · Balloon twisting · Glitter tattoos",
    },
    "knowledge": [
        ("About Colorful Smiles", """\
Colorful Smiles LLC ("Colorful Smiles by Asma Bohra") brings colour and creativity to events: face painting, henna, glitter tattoos, balloon twisting, paint and art & craft parties, and art workshops/lessons.
Based in Orland Park, Illinois. Website: https://www.colorfulsmiles.org  Email: colorful.smiles53@gmail.com
Booking: fill in the booking form on the website's contact page (https://www.colorfulsmiles.org/contact/) - the team replies within 24 hours to confirm. Or leave your details here and the team will reach out.

Services
- Face painting - the most booked service; for birthday parties, school and community events, festivals and corporate family days.
- Bridal henna - detailed bridal and Mehendi designs for the bride (and family); priced per booking - offer a quote.
- Henna tattoos - party henna for kids and adults, Eid/Mehendi gatherings; also henna with glitter.
- Glitter tattoos - quick, sparkly, popular at busy events.
- Balloon twisting - balloon animals and shapes; often paired with face painting.
- Paint parties and art & craft parties - a guided painting/craft activity for a group (kids' birthdays, classes, ladies' gatherings).
- Henna workshops - a group learns to apply henna.
- Drawing lessons (group or private), sand art and spin art - on request.
Services can be combined at one event, and more artists can be added for big crowds.

Events served: birthday parties, school functions and fun fairs, community and jamaat events, festivals, family gatherings, corporate events, holidays and summer camps. Small and large events (past events range from a handful of guests to 600). Available all year.
Where: all over Chicagoland - Chicago city and the south, west and north-west suburbs (for example Orland Park, Tinley Park, Naperville, Downers Grove, Elmhurst, Schaumburg, Des Plaines, Carol Stream, Joliet, Lockport, Palos Hills, Homewood) and north-west Indiana. Ask if you're further out.
Safety: safe, skin-friendly, non-toxic face paints made for children; clean, hygienic set-up.
Cancellation: full refund if cancelled at least 7 days before the event; cancellations within 7 days may incur a fee depending on the circumstances.

Not published - do NOT guess; offer to have the team get in touch: deposit amount, payment methods, exact travel fees, how many faces per hour, specific paint/henna brands.
"""),
        ("Typical pricing (from past bookings)", """\
Typical prices from Colorful Smiles' recent events (July-December 2026). Pricing is per artist, per hour. These are guides, not quotes: the team confirms the price for your date, location, guest count and services. Always say "typically" or "around", and offer to have the team send an exact quote.

Per artist, per hour
- Face painting, henna, balloon twisting, glitter tattoos: typically $120-150 per hour for one artist.
- Short 1-hour booking: around $120-165.
- 2 hours (the most popular length): typically $250-300.
- 3 hours: typically $350-410.
- 4 hours: around $450-600.
- Long days (6+ hours, e.g. festivals or school events): the hourly rate comes down - ask for a quote.

Bigger events
- Combining services (e.g. face painting + balloons) or large crowds usually means a second artist, priced per artist. Past examples: 2 artists for 3 hours around $750; a 600-guest event for 1.5 hours with several artists around $1,100.

Parties and workshops
- Art & craft party, 2 hours, ~15 kids: around $260.
- Henna workshop, 1.5 hours, ~20 people: around $260.

Booking ahead
- Many events are booked 1-2 weeks ahead; weekends in busy seasons (summer, fall festivals, Eid, holidays) often book 3-6 weeks ahead. Last-minute requests are sometimes possible - ask.
No sales tax has been charged on past bookings.
"""),
    ],
    "products": [
        {"name": "Henna Tattoos", "price": "from ~$120/hr", "image_url": "/static/sponsors/products/colorful-smiles/henna.jpg",
         "url": CS, "note": "Parties, Eid & Mehendi gatherings"},
        {"name": "Glitter Henna", "price": "from ~$120/hr", "image_url": "/static/sponsors/products/colorful-smiles/bridal-henna.jpg",
         "url": CS, "note": "Henna with a sparkle"},
        {"name": "Bridal Henna", "price": "Ask for a quote", "icon": "🌸", "url": CS, "note": "Detailed bridal & Mehendi designs"},
        {"name": "Face Painting", "price": "from ~$120/hr", "icon": "🎨", "url": CS, "note": "Our most booked service · skin-safe paints"},
        {"name": "Balloon Twisting", "price": "from ~$120/hr", "icon": "🎈", "url": CS, "note": "Great with face painting"},
        {"name": "Glitter Tattoos", "price": "from ~$120/hr", "icon": "✨", "url": CS, "note": "Quick & sparkly for busy events"},
        {"name": "Paint & Art Parties", "price": "~$260 / 2 hrs", "icon": "🖌️", "url": CS, "note": "Guided painting party, ~15 guests"},
        {"name": "Henna Workshop", "price": "~$260 / 1.5 hrs", "icon": "🌿", "url": CS, "note": "A group learns to apply henna"},
        {"name": "Big events", "price": "Ask for a quote", "icon": "🎪", "url": CS, "note": "Extra artists for fairs & festivals"},
    ],
}


MM = "https://minuteman.com/us/locations/il/orland-park/"

CONTENT["minuteman-press-orland-park"] = {
    "details": {
        "email": "mmporland@minutemanpress.com",
        "phone": "+1 708-403-8210",
        "website_url": MM,
        "tagline": "Wedding cards · Invitations · Custom envelopes | Eid & greeting cards · Business cards · Flyers | Banners · Signs · Custom apparel",
    },
    "knowledge": [
        ("About Minuteman Press Orland Park", """\
Minuteman Press of Orland Park is a full-service marketing, graphic design, print and production company, locally owned and operated, serving Orland Park and nearby communities (Homer Glen, Orland Hills, Tinley Park, Mokena, Frankfort, New Lenox) for over 25 years.
Address: 9226 W 159th Street, Orland Park, IL 60462
Phone: 708-403-8210  Email: mmporland@minutemanpress.com
Website: https://minuteman.com/us/locations/il/orland-park/ (get a free quote and send files online)
Hours: Monday-Friday 9:00 am - 5:00 pm; closed Saturday and Sunday (and Memorial Day).

What they print and make
- Weddings and celebrations: wedding invitations and cards, custom printed envelopes, invitations for any occasion (nikah, walima, aqiqah, birthdays, majlis/jaman invitations), greeting and holiday cards (e.g. Eid cards), table tents, menus, tickets, gift certificates.
- Stationery and business: business cards (including embossed), letterhead, envelopes, notepads/memo pads, forms, checks, stamps, labels and magnets, presentation folders, calendars.
- Marketing: flyers, brochures, postcards, rack cards, sell sheets, booklets, books, yearbooks, posters.
- Mailing: direct mail, Every Door Direct Mail (EDDM), variable data printing, mailing lists.
- Signs and large format: banners, pull-up banners, posters, yard signs, window, wall and floor graphics, vehicle graphics, stickers and decals, feather/teardrop flags, trade show supplies.
- Promotional products and apparel: pens, drinkware, bags, corporate gifts, plaques and awards (laser engraving), t-shirts, polos, sweatshirts, caps, outerwear - apparel printing and embroidery.
- Graphic design: their designers can design it for you; or pick a ready-made template and personalise it; or upload your own print-ready file.
- Online custom shop: 450+ products with no minimum order (t-shirts, hoodies, mugs, pens, bags...).

Ordering and payment
- Free quotes: ask here and the team will get back to you, or use "Get a Quote" on the website, or call.
- Volume discounts: yes, on many products - the larger the quantity, the bigger the savings.
- Deposit: in most cases a 50% deposit is required on orders; web-store orders are paid in full before production.
- Pick-up at the Orland Park store is available.

Not published - do NOT guess; offer to have the team get in touch with a quote: prices for any item, turnaround times, paper/card stock options, shipping costs.
"""),
    ],
    "products": [
        {"name": "Wedding Invitations & Cards", "price": "Free quote", "icon": "💍", "image_url": "/static/sponsors/products/minuteman-press-orland-park/wedding-invitations.jpg", "url": MM, "note": "Nikah, walima & reception cards"},
        {"name": "Custom Printed Envelopes", "price": "Free quote", "icon": "✉️", "image_url": "/static/sponsors/products/minuteman-press-orland-park/envelopes.jpg", "url": MM, "note": "Names, return address, logos"},
        {"name": "Invitations for Any Occasion", "price": "Free quote", "icon": "💌", "image_url": "/static/sponsors/products/minuteman-press-orland-park/invitations.jpg", "url": MM, "note": "Aqiqah, birthdays, majlis & events"},
        {"name": "Eid & Greeting Cards", "price": "Free quote", "icon": "🌙", "image_url": "/static/sponsors/products/minuteman-press-orland-park/eid-cards.jpg", "url": MM, "note": "Holiday and greeting cards"},
        {"name": "Business Cards & Stationery", "price": "Free quote", "icon": "🪪", "image_url": "/static/sponsors/products/minuteman-press-orland-park/business-cards.jpg", "url": MM, "note": "Including embossed cards, letterhead"},
        {"name": "Flyers, Brochures & Booklets", "price": "Free quote", "icon": "📄", "image_url": "/static/sponsors/products/minuteman-press-orland-park/brochures.jpg", "url": MM, "note": "Volume discounts available"},
        {"name": "Banners & Signs", "price": "Free quote", "icon": "🪧", "image_url": "/static/sponsors/products/minuteman-press-orland-park/banners.jpg", "url": MM, "note": "Banners, yard signs, window graphics"},
        {"name": "Custom Apparel", "price": "Free quote", "icon": "👕", "image_url": "/static/sponsors/products/minuteman-press-orland-park/apparel.jpg", "url": MM, "note": "T-shirts, polos, caps · printed or embroidered"},
        {"name": "Promotional Products", "price": "Free quote", "icon": "🎁", "url": MM, "note": "Pens, mugs, bags, plaques & awards"},
        {"name": "Graphic Design", "price": "Free quote", "icon": "🎨", "url": MM, "note": "Let their designers create it for you"},
    ],
}


def load(sponsor_id: str) -> None:
    c = CONTENT[sponsor_id]
    if not sponsors.get(sponsor_id, include_inactive=True):
        import seed_firestore  # a new sponsor: create it from the seed definition first
        seed = seed_firestore.SPONSORS.get(sponsor_id)
        if not seed:
            sys.exit(f"Sponsor {sponsor_id!r} not found - add it to scripts/seed_firestore.py.")
        db.client().collection(db.SPONSORS).document(sponsor_id).set({k: v for k, v in seed.items() if k != "knowledge"})
        sponsors.invalidate()
        print(f"Created sponsor {sponsor_id}.")
    sponsors.update(sponsor_id, c["details"])
    titles = {t for t, _ in c["knowledge"]}
    for k in sponsors.list_knowledge(sponsor_id):
        if k.get("title") in titles:
            sponsors.delete_knowledge(sponsor_id, k["id"])
    for title, text in c["knowledge"]:
        sponsors.add_knowledge(sponsor_id, title, text, "text", "scripts/sponsor_content.py")
    products = []
    for i, p in enumerate(c["products"], 1):
        if isinstance(p, tuple):  # Etched Memories shorthand: (name, price, wp image, product slug, note)
            n, pr, img, url, note = p
            p = {"name": n, "price": pr, "image_url": WP + img, "url": P + url, "note": note}
        products.append({"id": f"p{i}", "icon": "", **p})
    sponsors._save_products(sponsor_id, products)
    print(f"{sponsor_id}: {len(c['knowledge'])} knowledge docs, {len(products)} products, details updated "
          f"(database: {os.environ.get('FIRESTORE_DATABASE') or '(default)'})")


if __name__ == "__main__":
    for sid in sys.argv[1:] or list(CONTENT):
        load(sid)
