# Releasing a version

_How a version reaches the App Store. Its text and settings are in `appstore/listing.toml`; how its build is made and uploaded is in [CI.md](CI.md)._

## The listing

`appstore/listing.toml` holds what App Store Connect asks for with each version:

- for each language: the name, subtitle, description, keywords, promotional text, what's new, and the support, marketing and privacy policy addresses
- the version number, its copyright, how it is released once approved, and its build
- the category, the age-rating answers and the App Review notes

`appstore/publish.py` compares it with App Store Connect, or makes App Store Connect match it, through the App Store Connect API, with the key the TestFlight workflow uses. `.github/workflows/appstore.yml` runs it:

- A pushed commit whose message starts with `[appstore plan]` compares, and changes nothing.
- One whose message starts with `[appstore]` makes the changes, and creates the version first if it doesn't exist yet.
- By hand, from the Actions tab: App Store listing → Run workflow, with `plan` or `apply`.

Each run's summary lists:

- every field that differs, or that changed
- what App Store Connect holds that the listing doesn't, such as other languages and age-rating questions it doesn't answer
- the version's builds, the price, where the app is available, its in-app purchases and its screenshots
- what is still to do on the website

A field left out of the listing is left as App Store Connect has it. CI checks the listing on every push: required fields, App Store Connect's lengths, addresses, and that its version is `MARKETING_VERSION` in `project.yml`. `python3 appstore/publish.py check` does the same, and shows how much of each limit the text uses.

Once App Review has approved a version, its listing can't change, and `[appstore]` stops without changing anything. A plan still lists what differs. The next version brings the changes: raise `MARKETING_VERSION` in `project.yml` and `version.string` in the listing together, and `[appstore]` creates that version. Until then, only the screenshots can change, through a product page test (below).

The repository is public, and so are its workflow logs. So the App Review contact's name, phone number and email are not in the listing, and the script only says whether they are set. It needs only Python's standard library and the `openssl` command, which signs the API's tokens.

Keep the listing in step with the app: a change to what the app does or shows may change the description, the review notes or what's new.

## What only the website does

- **App Privacy**: the API can't set it. Camera C64 collects nothing, as its privacy manifest and privacy policy say, so the answer is "No, we do not collect data from this app".
- **The App Review contact**: under App Review Information, on the version's page.
- **Screenshots**: they must be taken on a phone, since the Simulator has no camera and its TV shows static.
  - App Store Connect requires 1 to 10 of an iPhone with Dynamic Island and a medium display, such as the iPhone 17 Pro: 1206 × 2622 upright, or 2622 × 1206 sideways, in PNG or JPEG ([its specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications), December 2026). Those of a Pro Max are optional.
  - The dev app's camera screen is the release app's; only its Settings differ.
  - Screenshots of sizes that no longer apply, such as the 2012 ones of 3.5 and 4-inch iPhones, are listed in Media Manager, under View All Sizes.
  - A live version's screenshots can change without a new version, through a product page test ([Apple's guide](https://developer.apple.com/help/app-store-connect/create-product-page-optimization-tests/apply-a-test-treatment-to-your-product-page)): add them to a test's treatment, submit it for review, then Apply Treatment to Current Product Page. That shows them to everyone and ends the test, whatever share of visitors it had. A plan lists each test's screenshots, with App Store Connect's reasons for any it turned down.
- **Other devices**: under Pricing and Availability, keep the app off Apple Silicon Macs and Apple Vision Pro, where iPhone apps can be offered too. A Mac can't tell how it is held, and on Vision Pro, apps get no camera.
- **Submitting**: Add for Review, then Submit for Review.
- **Releasing**: with `release = "MANUAL"`, an approved version waits for Release This Version.

## Releasing 3.0

The record, `com.camerac64`, holds the 2013 app, version 2.1, which the App Store no longer sells (plan, section 12). It also holds a 3.0 prepared in 2017 and never submitted: the listing takes it over. Its territories are all ticked under Pricing and Availability, but each says it can't sell the app.

1. Decide what is still open:
   - the name and the badge, against the Commodore trademark (plan, section 17)
   - the character ROM, while Cloanto hasn't answered (plan, section 17), and with it App Store Connect's content rights question, "Does your app contain, show, or access third-party content?", which is `app.content_rights` in the listing
   - the 2012 in-app purchase, `AXOLINK_C64_FILTERS`, which 3.0 doesn't sell, though the advanced modes' unlock is to honour it (plan, section 12)
   - the app icon, a placeholder so far
2. Try on phones what CI can't: milestone 3's "done, but for" items (plan, section 16), and an iPad, where App Review sometimes runs iPhone apps.
3. Upload a build to the release record: Actions → TestFlight → Run workflow, with `app: release` ([CI.md](CI.md)). TestFlight can't install it, since the record is removed from sale, so the dev app is where it gets tried.
4. Push a commit starting with `[appstore plan]`, read the run's summary, change the listing until it is right, then push one starting with `[appstore]`. Its build is the newest that App Store Connect has processed, so run `[appstore]` again if the build uploaded in step 3 was still processing.
5. On the website: App Privacy, the App Review contact, the screenshots, and the other devices.
6. Submit it.
7. Once Apple approves it, release it, and check under Pricing and Availability that the App Store can sell it again.
