#!/usr/bin/env python3
"""Keeps the app's App Store listing in step with appstore/listing.toml, through the App Store Connect API.

The listing is what App Store Connect asks for with each version: the description, keywords, age rating, App
Review notes and so on. Kept here rather than only on the website, each change can be read before it goes out
(docs/RELEASE.md).

Usage: python3 appstore/publish.py check   checks the listing offline: required fields, lengths, URLs
       python3 appstore/publish.py plan    shows how App Store Connect differs from the listing, changing nothing
       python3 appstore/publish.py apply   makes App Store Connect match the listing

plan and apply need an App Store Connect API key: its ID in ASC_KEY_ID, its issuer's in ASC_ISSUER_ID, and the
path of its .p8 file in ASC_KEY_PATH. Besides Python 3.11, they need only the openssl command, which signs the
API's tokens.

The repository is public, and so are its workflow logs, so the script never prints what App Store Connect keeps
private: the App Review contact's name, phone number and email, and any demo account.
"""

import base64
import collections
import difflib
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request

APPSTORE = pathlib.Path(__file__).resolve().parent
LISTING = APPSTORE / "listing.toml"
PROJECT = APPSTORE.parent / "project.yml"
API = "https://api.appstoreconnect.apple.com"

# Each language's fields, by their names in the listing and in the API: those of the app's information, which
# hold for every version, and those of the version.
APP_INFO_FIELDS = {"name": "name", "subtitle": "subtitle", "privacy_policy_url": "privacyPolicyUrl"}
VERSION_FIELDS = {
    "description": "description",
    "keywords": "keywords",
    "promotional_text": "promotionalText",
    "whats_new": "whatsNew",
    "support_url": "supportUrl",
    "marketing_url": "marketingUrl",
}
REQUIRED_FIELDS = ["name", "description", "keywords", "whats_new", "support_url", "privacy_policy_url"]
URL_FIELDS = ["privacy_policy_url", "support_url", "marketing_url"]
# App Store Connect's limits, in characters.
LIMITS = {"name": 30, "subtitle": 30, "promotional_text": 170, "keywords": 100, "description": 4000, "whats_new": 4000}
REVIEW_NOTES_LIMIT = 4000

RELEASE_TYPES = ["MANUAL", "AFTER_APPROVAL"]
AGE_RATING_LEVELS = ["NONE", "INFREQUENT_OR_MILD", "FREQUENT_OR_INTENSE", "INFREQUENT", "FREQUENT"]
CONTENT_RIGHTS = ["DOES_NOT_USE_THIRD_PARTY_CONTENT", "USES_THIRD_PARTY_CONTENT"]
# The states in which a version's listing, or the app's information, can still change.
EDITABLE_STATES = {"PREPARE_FOR_SUBMISSION", "DEVELOPER_REJECTED", "REJECTED", "METADATA_REJECTED", "INVALID_BINARY"}
# The states of a version submitted for review that App Review hasn't finished with.
REVIEW_STATES = {"READY_FOR_REVIEW", "WAITING_FOR_REVIEW", "IN_REVIEW", "WAITING_FOR_EXPORT_COMPLIANCE"}
# What a version takes, once App Review has approved the one before it, to bring the listing's changes.
NEXT_VERSION = (
    "A new version brings the listing's changes: raise MARKETING_VERSION in project.yml and version.string in the "
    "listing together (docs/RELEASE.md)."
)
# The age-rating declaration's attributes that are not questions to answer: overrides, a link, and Korea's
# classification number for games.
AGE_RATING_NOT_ASKED = {
    "kidsAgeBand",
    "ageRatingOverride",
    "ageRatingOverrideV2",
    "koreaAgeRatingOverride",
    "seventeenPlus",
    "gamblingAndContests",
    "developerAgeRatingInfoUrl",
    "gracRatingClassificationNumber",
}
# The App Review contact's details, which the script reads only to say whether they are there.
CONTACT_FIELDS = ["contactFirstName", "contactLastName", "contactPhone", "contactEmail"]
# The screenshots App Store Connect requires of an iPhone app, as its screenshot specifications said in December
# 2026: those of an iPhone with Dynamic Island and a medium display, such as the iPhone 17 Pro, 1206 by 2622.
REQUIRED_SCREENSHOTS = "APP_IPHONE_61"
# Those of today's iPhones: the larger ones, which are optional, and the required ones.
IPHONE_SCREENSHOTS = ["APP_IPHONE_67", "APP_IPHONE_65", REQUIRED_SCREENSHOTS]


def load():
    with LISTING.open("rb") as file:
        return tomllib.load(file)


def text(value):
    """A field's text as App Store Connect keeps it: without the blank lines around it."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value).replace("\r\n", "\n").strip()


def keywords(value):
    """Keywords as App Store Connect keeps them: separated by commas alone."""
    return ",".join(word.strip() for word in (text(value) or "").split(","))


def check(listing):
    """The listing's problems, as sentences: none if it can be sent."""
    problems = []
    if not listing.get("bundle_id"):
        problems.append("bundle_id is missing")
    version = listing.get("version", {})
    string = str(version.get("string", ""))
    if not re.fullmatch(r"\d+(\.\d+){0,2}", string):
        problems.append(f"version.string {string!r} is not a version number such as 3.0")
    else:
        marketing = re.search(r'MARKETING_VERSION:\s*"?([\d.]+)"?', PROJECT.read_text())
        if marketing and marketing.group(1) != string:
            problems.append(f"version.string is {string}, but MARKETING_VERSION in project.yml is {marketing.group(1)}")
    if not text(version.get("copyright")):
        problems.append("version.copyright is missing")
    if version.get("release") not in RELEASE_TYPES:
        problems.append(f"version.release must be one of {', '.join(RELEASE_TYPES)}")
    build = str(version.get("build", ""))
    if build != "latest" and not build.isdigit():
        problems.append('version.build must be "latest" or a build number')

    app = listing.get("app", {})
    if not app.get("primary_category"):
        problems.append("app.primary_category is missing")
    if "content_rights" in app and app["content_rights"] not in CONTENT_RIGHTS:
        problems.append(f"app.content_rights must be one of {', '.join(CONTENT_RIGHTS)}")

    for key, value in listing.get("age_rating", {}).items():
        if not isinstance(value, bool) and value not in AGE_RATING_LEVELS:
            problems.append(f"age_rating.{key} must be true, false or one of {', '.join(AGE_RATING_LEVELS)}")

    review = listing.get("review", {})
    notes = text(review.get("notes")) or ""
    if not notes:
        problems.append("review.notes is missing")
    elif len(notes) > REVIEW_NOTES_LIMIT:
        problems.append(f"review.notes has {len(notes)} characters, more than {REVIEW_NOTES_LIMIT}")
    if "demo_account_required" in review and not isinstance(review["demo_account_required"], bool):
        problems.append("review.demo_account_required must be true or false")

    localizations = listing.get("localizations", {})
    if not localizations:
        problems.append("there is no [localizations.<language>] section")
    for locale, fields in localizations.items():
        for key in sorted(set(fields) - set(APP_INFO_FIELDS) - set(VERSION_FIELDS)):
            problems.append(f"{locale}: unknown field {key}")
        for key in REQUIRED_FIELDS:
            if not text(fields.get(key)):
                problems.append(f"{locale}: {key} is missing")
        for key, limit in LIMITS.items():
            length = len(text(fields.get(key)) or "")
            if length > limit:
                problems.append(f"{locale}: {key} has {length} characters, more than {limit}")
        for key in URL_FIELDS:
            value = text(fields.get(key))
            if value and not re.fullmatch(r"https://\S+", value):
                problems.append(f"{locale}: {key} is not an https:// address")
        if "keywords" in fields and "" in keywords(fields["keywords"]).split(","):
            problems.append(f"{locale}: keywords has an empty keyword")
    return problems


def describe_lengths(listing):
    """How much of each limited field the listing uses."""
    lines = []
    for locale, fields in listing.get("localizations", {}).items():
        lines.append(f"{locale}:")
        for key, limit in LIMITS.items():
            if key in fields:
                lines.append(f"  {key}: {len(text(fields[key]) or '')} of {limit} characters")
    notes = text(listing.get("review", {}).get("notes")) or ""
    lines.append(f"review notes: {len(notes)} of {REVIEW_NOTES_LIMIT} characters")
    return "\n".join(lines)


# The App Store Connect API.


class APIError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def base64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def raw_signature(der):
    """An ECDSA signature as JSON Web Tokens hold it, r then s in 32 bytes each, from openssl's DER."""

    def length(at):
        value = der[at]
        if value < 0x80:
            return value, at + 1
        count = value & 0x7F
        return int.from_bytes(der[at + 1 : at + 1 + count], "big"), at + 1 + count

    if der[0] != 0x30:
        raise ValueError("not a DER signature")
    _, at = length(1)
    numbers = []
    for _ in range(2):
        if der[at] != 0x02:
            raise ValueError("not a DER signature")
        size, at = length(at + 1)
        numbers.append(int.from_bytes(der[at : at + size], "big"))
        at += size
    return b"".join(number.to_bytes(32, "big") for number in numbers)


def make_token(key_id, issuer_id, key_path):
    """A token for the API, signed with the key, which holds for 18 minutes: Apple accepts at most 20."""
    now = int(time.time())
    header = {"alg": "ES256", "kid": key_id, "typ": "JWT"}
    payload = {"iss": issuer_id, "iat": now, "exp": now + 18 * 60, "aud": "appstoreconnect-v1"}
    signed = b".".join(base64url(json.dumps(part, separators=(",", ":")).encode()) for part in (header, payload))
    der = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", key_path], input=signed, capture_output=True, check=True
    ).stdout
    return (signed + b"." + base64url(raw_signature(der))).decode()


def describe_errors(body):
    try:
        errors = json.loads(body).get("errors", [])
        message = "; ".join(f"{error.get('title', '')}: {error.get('detail', '')}" for error in errors)
    except (ValueError, AttributeError):
        message = body.decode(errors="replace")
    return message[:1000]


class Connect:
    def __init__(self, key_id, issuer_id, key_path):
        self.key_id, self.issuer_id, self.key_path = key_id, issuer_id, key_path
        self.token, self.token_time = None, 0.0

    def authorization(self):
        if self.token is None or time.time() - self.token_time > 10 * 60:
            self.token, self.token_time = make_token(self.key_id, self.issuer_id, self.key_path), time.time()
        return "Bearer " + self.token

    def request(self, method, path, body=None, params=None):
        url = path if path.startswith("https://") else API + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = None if body is None else json.dumps(body).encode()
        where = f"{method} {urllib.parse.urlsplit(url).path}"
        for attempt in range(5):
            request = urllib.request.Request(url, data=data, method=method)
            request.add_header("Authorization", self.authorization())
            if data is not None:
                request.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    raw = response.read()
                return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as error:
                detail = error.read()
                if (error.code == 429 or error.code >= 500) and attempt < 4:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise APIError(f"{where} failed with {error.code}: {describe_errors(detail)}", error.code) from None
            except urllib.error.URLError as error:
                if attempt < 4:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise APIError(f"{where} failed: {error.reason}") from None
        raise APIError(f"{where} failed")

    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def get_all(self, path, params=None):
        """Every item of a list, page after page."""
        page = self.get(path, params)
        items = list(page.get("data") or [])
        while next_page := (page.get("links") or {}).get("next"):
            page = self.get(next_page)
            items += page.get("data") or []
        return items

    def find(self, path, params=None):
        """The one item at the path, or None if there is none."""
        try:
            return self.get(path, params).get("data")
        except APIError as error:
            if error.status == 404:
                return None
            raise


# Comparing and publishing.


def state(item):
    attributes = item["attributes"]
    return attributes.get("appVersionState") or attributes.get("state") or attributes.get("appStoreState") or "?"


def describe_screenshot(shot):
    """A screenshot's size, type and processing state, with App Store Connect's reasons if it was turned down. Not
    its file name, which is the uploader's."""
    attributes = shot["attributes"]
    image = attributes.get("imageAsset") or {}
    delivery = attributes.get("assetDeliveryState") or {}
    size = f"{image['width']} by {image['height']}" if image.get("width") else "size unknown"
    name = attributes.get("fileName") or ""
    kind = name.rsplit(".", 1)[-1].upper() if "." in name else "no extension"
    line = f"{size}, {kind}, {attributes.get('fileSize')} bytes, {delivery.get('state')}"
    for problem in (delivery.get("errors") or []) + (delivery.get("warnings") or []):
        line += f"; {problem.get('code')}: {problem.get('description')}"
    return line


def shown(value):
    if value is None or value == "":
        return "(none)"
    return text(value)


def relationship(kind, identifier):
    return {"data": {"type": kind, "id": identifier}}


class Publisher:
    def __init__(self, connect, listing, apply):
        self.api = connect
        self.listing = listing
        self.apply = apply
        self.changes = 0
        self.todo = []
        self.wanted = str(listing["version"]["string"])
        # The version's state, or None while it doesn't exist.
        self.version_state = None

    @property
    def preparing(self):
        """Whether the version is still being prepared: it doesn't exist yet, or its listing can still change."""
        return self.version_state is None or self.version_state in EDITABLE_STATES

    @property
    def approved(self):
        """Whether App Review has approved the version, so that only a new version can change its listing."""
        return not self.preparing and self.version_state not in REVIEW_STATES

    def say(self, line=""):
        print(line, flush=True)

    def heading(self, title):
        self.say()
        self.say(f"== {title}")

    def compare(self, label, old, new):
        """Says how a field changes, if it does, and whether it does."""
        old_text, new_text = text(old) or "", text(new) or ""
        if old_text == new_text:
            self.say(f"  {label}: unchanged")
            return False
        self.changes += 1
        if "\n" in old_text + new_text or max(len(old_text), len(new_text)) > 60:
            self.say(f"  {label}:")
            diff = difflib.unified_diff(old_text.splitlines(), new_text.splitlines(), lineterm="", n=1)
            for line in list(diff)[2:]:
                self.say(f"    {line}")
        else:
            self.say(f"  {label}: {shown(old)} -> {shown(new)}")
        return True

    def patch(self, kind, identifier, attributes=None, relationships=None):
        if not self.apply or not (attributes or relationships):
            return
        data = {"type": kind, "id": identifier}
        if attributes:
            data["attributes"] = attributes
        if relationships:
            data["relationships"] = relationships
        self.api.request("PATCH", f"/v1/{kind}/{identifier}", {"data": data})

    def create(self, kind, attributes, relationships):
        if not self.apply:
            return None
        body = {"data": {"type": kind, "attributes": attributes, "relationships": relationships}}
        return self.api.request("POST", f"/v1/{kind}", body)["data"]

    def run(self):
        app = self.find_app()
        version, base = self.version(app)
        info, info_editable = self.app_info(app)
        if info:
            self.app_info_localizations(info, info_editable)
            self.category(info, info_editable)
            self.age_rating(info, info_editable)
        localizations = self.version_localizations(version, base)
        self.review(version, base)
        self.build(app, version)
        self.content_rights(app)
        for report in (self.price, self.availability, self.purchases, self.tests):
            try:
                report(app)
            except APIError as error:
                self.say(f"  could not read it: {error}")
        try:
            self.screenshots(localizations)
        except APIError as error:
            self.say(f"  could not read them: {error}")
        self.summary()

    def find_app(self):
        bundle_id = self.listing["bundle_id"]
        apps = self.api.get_all("/v1/apps", {"filter[bundleId]": bundle_id})
        app = next((app for app in apps if app["attributes"].get("bundleId") == bundle_id), None)
        if app is None:
            raise APIError(f"App Store Connect has no app with the bundle ID {bundle_id}")
        attributes = app["attributes"]
        self.heading("App")
        self.say(f"  {attributes.get('name')} ({bundle_id}), primary language {attributes.get('primaryLocale')}")
        return app

    def version(self, app):
        """The version the listing is for, or None if it doesn't exist yet and this is a plan, and the one it
        follows, which a plan compares with until then."""
        self.heading("Versions")
        versions = self.api.get_all(f"/v1/apps/{app['id']}/appStoreVersions", {"filter[platform]": "IOS"})
        versions.sort(key=lambda version: version["attributes"].get("createdDate") or "")
        for item in versions:
            attributes = item["attributes"]
            created = (attributes.get("createdDate") or "")[:10]
            self.say(f"  {attributes.get('versionString')}: {state(item)}, created {created}")
        version = next((item for item in versions if item["attributes"].get("versionString") == self.wanted), None)
        others = [item for item in versions if item is not version]
        base = others[-1] if others else None

        settings = self.listing["version"]
        attributes = {"copyright": text(settings["copyright"]), "releaseType": settings["release"]}
        if version is None:
            self.say(f"  Version {self.wanted} doesn't exist yet: it will be created, with")
            self.changes += 1
            for key, value in attributes.items():
                self.say(f"    {key}: {value}")
            if self.apply:
                body = {"platform": "IOS", "versionString": self.wanted, **attributes}
                version = self.create("appStoreVersions", body, {"app": relationship("apps", app["id"])})
                self.version_state = state(version)
                self.say(f"  Created version {self.wanted}.")
            return version, base

        self.version_state = state(version)
        self.say(f"  Version {self.wanted}:")
        if not self.preparing:
            message = f"Version {self.wanted} is {self.version_state}, so its listing can't change now"
            if self.apply:
                raise APIError(f"{message}. {NEXT_VERSION}" if self.approved else message)
            self.say(f"  {message}.")
        current = version["attributes"]
        updates = {key: value for key, value in attributes.items() if self.compare(key, current.get(key), value)}
        self.patch("appStoreVersions", version["id"], updates)
        return version, base

    def app_info(self, app):
        """The app's information: the one being prepared with the version, if there is one."""
        self.heading("App information")
        infos = self.api.get_all(f"/v1/apps/{app['id']}/appInfos")
        for info in infos:
            self.say(f"  {state(info)}, age rating {info['attributes'].get('appStoreAgeRating')}")
        editable = [info for info in infos if state(info) in EDITABLE_STATES]
        if not infos:
            return None, False
        if not editable:
            self.say("  It can change only while a version is being prepared: this compares with the current one.")
        return (editable or infos)[0], bool(editable)

    def skip_if_not_editable(self, editable):
        if self.apply and not editable:
            self.say("  Skipped: App Store Connect doesn't let the app's information change now.")
            self.todo.append("Run [appstore] again: the app's information couldn't change this time")
            return True
        return False

    def app_info_localizations(self, info, editable):
        existing = {
            item["attributes"]["locale"]: item
            for item in self.api.get_all(f"/v1/appInfos/{info['id']}/appInfoLocalizations")
        }
        for locale, fields in self.listing["localizations"].items():
            self.heading(f"App information, {locale}")
            current = existing.get(locale)
            attributes = current["attributes"] if current else {}
            updates = {}
            for key, name in APP_INFO_FIELDS.items():
                if key in fields and self.compare(key, attributes.get(name), fields[key]):
                    updates[name] = text(fields[key]) or None
            if not updates or self.skip_if_not_editable(editable):
                continue
            if current:
                self.patch("appInfoLocalizations", current["id"], updates)
            else:
                self.create(
                    "appInfoLocalizations",
                    {"locale": locale, **updates},
                    {"appInfo": relationship("appInfos", info["id"])},
                )
        others = sorted(set(existing) - set(self.listing["localizations"]))
        if others:
            self.say(f"  Also in App Store Connect, but not in the listing: {', '.join(others)}")
            self.todo.append(f"Languages not in the listing, whose text is left as it was: {', '.join(others)}")

    def category(self, info, editable):
        self.heading("Category")
        wanted = self.listing["app"]["primary_category"]
        current = self.api.find(f"/v1/appInfos/{info['id']}/primaryCategory")
        changed = self.compare("primary category", current["id"] if current else None, wanted)
        if changed and not self.skip_if_not_editable(editable):
            self.patch("appInfos", info["id"], relationships={"primaryCategory": relationship("appCategories", wanted)})

    def age_rating(self, info, editable):
        self.heading("Age rating")
        declaration = self.api.find(f"/v1/appInfos/{info['id']}/ageRatingDeclaration")
        if declaration is None:
            self.say("  App Store Connect has no age-rating declaration to answer.")
            return
        current = declaration["attributes"]
        wanted = self.listing.get("age_rating", {})
        updates = {}
        for key, value in wanted.items():
            if key not in current:
                self.say(f"  {key}: App Store Connect asks no such question")
                self.todo.append(f"Remove age_rating.{key} from the listing: App Store Connect doesn't ask it")
            elif self.compare(key, current[key], value):
                updates[key] = value
        elsewhere = {
            key: value for key, value in current.items() if key not in wanted and key not in AGE_RATING_NOT_ASKED
        }
        answered = {key: value for key, value in elsewhere.items() if value is not None}
        unanswered = sorted(key for key, value in elsewhere.items() if value is None)
        if answered:
            self.say("  Answered in App Store Connect, not in the listing:")
            for key, value in sorted(answered.items()):
                self.say(f"    {key}: {shown(value)}")
        if unanswered:
            self.say(f"  Not answered yet: {', '.join(unanswered)}")
            self.todo.append(f"Age-rating questions the listing doesn't answer yet: {', '.join(unanswered)}")
        if updates and not self.skip_if_not_editable(editable):
            self.patch("ageRatingDeclarations", declaration["id"], updates)

    def version_localizations(self, version, base):
        """Compares each language's text, and returns its ID, for the screenshots."""
        source = version or base
        existing = {}
        if source:
            for item in self.api.get_all(f"/v1/appStoreVersions/{source['id']}/appStoreVersionLocalizations"):
                existing[item["attributes"]["locale"]] = item
        compared = "" if version or not base else f", compared with {base['attributes'].get('versionString')}"
        for locale, fields in self.listing["localizations"].items():
            self.heading(f"Version {self.wanted}, {locale}{compared}")
            current = existing.get(locale)
            attributes = current["attributes"] if current else {}
            updates = {}
            for key, name in VERSION_FIELDS.items():
                if key not in fields:
                    continue
                value = keywords(fields[key]) if key == "keywords" else text(fields[key])
                old = keywords(attributes.get(name)) if key == "keywords" else attributes.get(name)
                if self.compare(key, old, value):
                    updates[name] = value or None
            if not version or not updates:
                continue
            if current:
                self.patch("appStoreVersionLocalizations", current["id"], updates)
            else:
                created = self.create(
                    "appStoreVersionLocalizations",
                    {"locale": locale, **updates},
                    {"appStoreVersion": relationship("appStoreVersions", version["id"])},
                )
                if created:
                    existing[locale] = created
        others = sorted(set(existing) - set(self.listing["localizations"]))
        if others:
            self.say(f"  Also in App Store Connect, but not in the listing: {', '.join(others)}")
        return {locale: item["id"] for locale, item in existing.items()}

    def review(self, version, base):
        self.heading("App Review")
        source = version or base
        detail = self.api.find(f"/v1/appStoreVersions/{source['id']}/appStoreReviewDetail") if source else None
        attributes = detail["attributes"] if detail else {}
        missing = [field for field in CONTACT_FIELDS if not attributes.get(field)]
        if missing:
            self.say(f"  Contact: missing {', '.join(missing)}")
            self.todo.append("Enter the App Review contact: the version's page, App Review Information")
        else:
            self.say("  Contact: complete")
        settings = self.listing["review"]
        updates = {}
        if self.compare("notes", attributes.get("notes"), settings["notes"]):
            updates["notes"] = text(settings["notes"])
        if "demo_account_required" in settings:
            required = settings["demo_account_required"]
            if self.compare("demo account required", attributes.get("demoAccountRequired"), required):
                updates["demoAccountRequired"] = required
        if not version or not updates:
            return
        if detail:
            self.patch("appStoreReviewDetails", detail["id"], updates)
        else:
            self.create(
                "appStoreReviewDetails", updates, {"appStoreVersion": relationship("appStoreVersions", version["id"])}
            )

    def build(self, app, version):
        self.heading("Build")
        params = {
            "filter[app]": app["id"],
            "filter[preReleaseVersion.version]": self.wanted,
            "sort": "-uploadedDate",
            "limit": 10,
        }
        builds = self.api.get("/v1/builds", params).get("data") or []
        for item in builds:
            attributes = item["attributes"]
            expired = ", expired" if attributes.get("expired") else ""
            uploaded = (attributes.get("uploadedDate") or "")[:10]
            self.say(
                f"  {attributes.get('version')}: {attributes.get('processingState')}{expired}, uploaded {uploaded}"
            )
        usable = [
            item
            for item in builds
            if item["attributes"].get("processingState") == "VALID" and not item["attributes"].get("expired")
        ]
        choice = str(self.listing["version"]["build"])
        if choice == "latest":
            chosen = usable[0] if usable else None
        else:
            chosen = next((item for item in usable if item["attributes"].get("version") == choice), None)
        if chosen is None:
            self.say(f"  No build of {self.wanted} to choose yet.")
            self.todo.append(
                f"Upload a build of {self.wanted}: Actions, TestFlight, Run workflow, app: release (docs/CI.md)"
            )
            return
        current = self.api.find(f"/v1/appStoreVersions/{version['id']}/build") if version else None
        old = current["attributes"].get("version") if current else None
        if self.compare("build", old, chosen["attributes"].get("version")) and version and self.apply:
            body = {"data": {"type": "builds", "id": chosen["id"]}}
            self.api.request("PATCH", f"/v1/appStoreVersions/{version['id']}/relationships/build", body)

    def content_rights(self, app):
        self.heading("Content rights")
        current = app["attributes"].get("contentRightsDeclaration")
        wanted = self.listing["app"].get("content_rights")
        if wanted is None:
            self.say(f"  {shown(current)}: not set by the listing")
            if not current:
                self.todo.append("Answer the content rights question (app.content_rights, docs/RELEASE.md)")
        elif self.compare("content rights", current, wanted):
            self.patch("apps", app["id"], {"contentRightsDeclaration": wanted})

    def price(self, app):
        self.heading("Price")
        schedule = self.api.find(f"/v1/apps/{app['id']}/appPriceSchedule")
        if schedule is None:
            self.say("  No price yet.")
            self.todo.append("Set the price to free: Pricing and Availability")
            return
        territory = self.api.find(f"/v1/appPriceSchedules/{schedule['id']}/baseTerritory")
        params = {"include": "appPricePoint", "limit": 50}
        if territory:
            params["filter[territory]"] = territory["id"]
        page = self.api.get(f"/v1/appPriceSchedules/{schedule['id']}/manualPrices", params)
        points = {
            item["id"]: item["attributes"] for item in page.get("included") or [] if item["type"] == "appPricePoints"
        }
        free = False
        for price in page.get("data") or []:
            point = (price.get("relationships", {}).get("appPricePoint") or {}).get("data") or {}
            customer_price = points.get(point.get("id"), {}).get("customerPrice")
            attributes = price["attributes"]
            dates = f"from {attributes.get('startDate') or 'the start'} to {attributes.get('endDate') or 'now'}"
            self.say(f"  {territory['id'] if territory else '?'}: {customer_price}, {dates}")
            if not attributes.get("endDate") and customer_price is not None and float(customer_price) == 0:
                free = True
        if not free:
            self.todo.append("Make the app free: Pricing and Availability")

    def availability(self, app):
        self.heading("Availability")
        availability = self.api.find(f"/v1/apps/{app['id']}/appAvailabilityV2")
        if availability is None:
            self.say("  Not set.")
            return
        territories = self.api.get_all(
            f"/v2/appAvailabilities/{availability['id']}/territoryAvailabilities", {"limit": 200}
        )
        available = sum(1 for item in territories if item["attributes"].get("available"))
        new = availability["attributes"].get("availableInNewTerritories")
        self.say(f"  Available in {available} of {len(territories)} territories; in new territories: {shown(new)}")
        statuses = collections.Counter(
            status for item in territories for status in item["attributes"].get("contentStatuses") or []
        )
        for status, count in statuses.most_common():
            self.say(f"    {status}: {count}")
        if available == 0:
            self.todo.append("Once Apple approves the version, make the app available: Pricing and Availability")
        elif statuses.get("CANNOT_SELL") == len(territories):
            self.todo.append(
                "Once Apple approves the version, check that it can be sold: every territory says CANNOT_SELL now"
            )

    def purchases(self, app):
        self.heading("In-app purchases")
        items = self.api.get_all(f"/v1/apps/{app['id']}/inAppPurchasesV2", {"limit": 200})
        if not items:
            self.say("  None.")
        for item in items:
            attributes = item["attributes"]
            self.say(
                f"  {attributes.get('productId')}: {attributes.get('name')}, "
                f"{attributes.get('inAppPurchaseType')}, {attributes.get('state')}"
            )
            if attributes.get("state") == "APPROVED":
                self.todo.append(
                    f"Decide whether {attributes.get('productId')} stays on sale, as {self.wanted} sells nothing "
                    "(docs/RELEASE.md)"
                )

    def tests(self, app):
        """The product page tests, whose treatments can replace a live version's screenshots (docs/RELEASE.md)."""
        self.heading("Product page tests")
        tests = self.api.get_all(f"/v1/apps/{app['id']}/appStoreVersionExperimentsV2")
        if not tests:
            self.say("  None.")
        for test in tests:
            attributes = test["attributes"]
            now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
            dates = "".join(
                f", {past if attributes[key][:19] <= now else future} {attributes[key][:10]}"
                for key, past, future in (("startDate", "started", "starts"), ("endDate", "ended", "ends"))
                if attributes.get(key)
            )
            self.say(
                f"  {attributes.get('name')}: {attributes.get('state')}, "
                f"{attributes.get('trafficProportion')}% of visitors{dates}"
            )
            for treatment in self.api.get_all(
                f"/v2/appStoreVersionExperiments/{test['id']}/appStoreVersionExperimentTreatments"
            ):
                promoted = treatment["attributes"].get("promotedDate")
                applied = f", applied to the product page {promoted[:10]}" if promoted else ""
                self.say(f"    {treatment['attributes'].get('name')}{applied}:")
                for localization in self.api.get_all(
                    f"/v1/appStoreVersionExperimentTreatments/{treatment['id']}"
                    "/appStoreVersionExperimentTreatmentLocalizations"
                ):
                    locale = localization["attributes"].get("locale")
                    for item in self.api.get_all(
                        f"/v1/appStoreVersionExperimentTreatmentLocalizations/{localization['id']}/appScreenshotSets"
                    ):
                        self.say(f"      {locale}, {item['attributes'].get('screenshotDisplayType')}:")
                        shots = self.api.get_all(f"/v1/appScreenshotSets/{item['id']}/appScreenshots")
                        for number, shot in enumerate(shots, 1):
                            self.say(f"        {number}. {describe_screenshot(shot)}")

    def screenshots(self, localizations):
        self.heading("Screenshots")
        for locale, identifier in sorted(localizations.items()):
            sets = self.api.get_all(f"/v1/appStoreVersionLocalizations/{identifier}/appScreenshotSets")
            counts = {}
            for item in sets:
                shots = self.api.get_all(f"/v1/appScreenshotSets/{item['id']}/appScreenshots")
                counts[item["attributes"].get("screenshotDisplayType")] = len(shots)
            listed = ", ".join(f"{kind} ({count})" for kind, count in sorted(counts.items())) or "none"
            self.say(f"  {locale}: {listed}")
            if not counts.get(REQUIRED_SCREENSHOTS):
                how = ", through a product page test or with the next version" if self.approved else ""
                self.todo.append(
                    f"Add {locale} screenshots from an iPhone 17 Pro or similar, 1206 by 2622{how} (docs/RELEASE.md)"
                )
            older = sorted(kind for kind, count in counts.items() if count and kind not in IPHONE_SCREENSHOTS)
            if older:
                remove = "With the next version, remove" if self.approved else "Remove"
                self.todo.append(
                    f"{remove} the {locale} screenshots of other sizes, from an earlier version: {', '.join(older)}"
                )

    def summary(self):
        self.heading("Summary")
        if self.apply:
            self.say(f"  Made {self.changes} changes.")
        elif self.changes and self.preparing:
            self.say(f"  {self.changes} changes to make: a commit whose message starts with [appstore] makes them.")
        elif self.changes:
            self.say(
                f"  {self.changes} differences, which can't be sent while version {self.wanted} is "
                f"{self.version_state}."
            )
            if self.approved:
                self.say(f"  {NEXT_VERSION}")
        else:
            self.say("  App Store Connect matches the listing.")
        todo = list(self.todo)
        if self.preparing:
            todo += [
                "App Privacy: Data Not Collected, which the API can't set",
                "Availability on Apple Silicon Macs and Apple Vision Pro: off",
                "Add the version for review, and submit it",
            ]
        elif self.version_state == "PENDING_DEVELOPER_RELEASE":
            todo.append(f"Release version {self.wanted}: App Review has approved it")
        self.say()
        if not todo:
            self.say("  Nothing left to do on the website.")
            return
        self.say("  Still to do on the website (docs/RELEASE.md):")
        for item in todo:
            self.say(f"  - {item}")


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else None
    if command not in ("check", "plan", "apply"):
        print(__doc__)
        return 2
    listing = load()
    problems = check(listing)
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if problems:
        return 1
    if command == "check":
        print(describe_lengths(listing))
        return 0
    settings = {name: os.environ.get(name) for name in ("ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH")}
    missing = [name for name, value in settings.items() if not value]
    if missing:
        print(f"error: {', '.join(missing)} must be set (see the top of this script)", file=sys.stderr)
        return 1
    connect = Connect(settings["ASC_KEY_ID"], settings["ASC_ISSUER_ID"], settings["ASC_KEY_PATH"])
    try:
        Publisher(connect, listing, command == "apply").run()
    except APIError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
