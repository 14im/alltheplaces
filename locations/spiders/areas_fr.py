import re
from typing import Iterable

import chompjs
from scrapy import Request
from scrapy.http import Response, TextResponse

from locations.categories import Categories, apply_category
from locations.hours import DAYS_FR, OpeningHours, sanitise_day
from locations.items import Feature
from locations.json_blob_spider import JSONBlobSpider
from locations.pipelines.address_clean_up import merge_address_lines


class AreasFRSpider(JSONBlobSpider):
    name = "areas_fr"
    item_attributes = {"brand": "Aréas Assurances", "brand_wikidata": "Q126901086"}
    start_urls = ["https://www.areas.fr/trouver-une-agence"]

    def extract_json(self, response: TextResponse) -> dict:
        return chompjs.parse_js_object(response.text.split("var listeAgents", 1)[1])

    def post_process_item(self, item: Feature, response: TextResponse, feature: dict) -> Iterable[Request]:
        # Set only on closed agencies: it replaces their address with the head office's
        if feature["txtFerme"]:
            return

        # "Agence ... Sarl" is the operating company, not a place
        if feature["n"].startswith("Agence ") and "sarl" not in feature["n"].lower():
            item["branch"] = feature["n"].removeprefix("Agence ")
        else:
            item["operator"] = feature["n"]
        item["street_address"] = merge_address_lines([feature["adr1"], feature["adr2"]])
        # Some postcodes have lost their leading zero
        item["postcode"] = feature["cp"].strip().zfill(5)
        item["city"] = feature["v"]
        item["phone"] = feature["t"]
        item["website"] = response.urljoin(feature["l"])
        apply_category(Categories.OFFICE_INSURANCE, item)

        # A few agencies share a page URL
        yield Request(item["website"], self.parse_hours, cb_kwargs={"item": item}, dont_filter=True)

    def parse_hours(self, response: Response, item: Feature) -> Iterable[Feature]:
        # A shared page only describes one of its agencies
        if f'"id":"{item["ref"]}"' in response.text:
            oh = OpeningHours()
            for rule in response.css("ul.horairesAgent li"):
                # The label may carry a date: "Mardi 01 Décembre"
                if not (day := sanitise_day(rule.css("span.jour::text").get("").split(" ")[0], DAYS_FR)):
                    continue
                times = " ".join(rule.css("span:not(.jour)::text").getall())
                # "Sur RDV" (by appointment) slots carry no times
                ranges = re.findall(r"(\d+)h(\d*) (\d+)h(\d*)", times)
                for start_hour, start_minute, end_hour, end_minute in ranges:
                    oh.add_range(day, f"{start_hour}:{start_minute or '00'}", f"{end_hour}:{end_minute or '00'}")
                if not ranges and "Fermé" in times and "Sur RDV" not in times:
                    oh.set_closed(day)
            # Appointment-only agencies would otherwise be left with just the closed days
            if any(oh.day_hours.values()):
                item["opening_hours"] = oh
        yield item
