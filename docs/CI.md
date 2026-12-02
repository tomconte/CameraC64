# Building and testing without a Mac

## CI

`.github/workflows/ci.yml` runs on every push and on pull requests from forks:

| Job | Runner | Steps |
|---|---|---|
| C64Core and tools (Linux) | `ubuntu-latest`, `swift:6.3.3-noble` container | `swift format lint`; reassemble the display programs with cc65 and check that `DisplayPrograms.swift` is unchanged; build and test `C64Core`, in debug and optimised; test the tools; run the quality benchmark and check its scores against `Tools/Benchmark/scores.txt` |
| App (iOS) | `macos-26` or the [self-hosted Mac](#the-self-hosted-mac), Xcode 26.6 | check that the skin in the asset catalog matches `design/svg` (`design/export_skin.py --check`); generate the project with XcodeGen, run the tests in the iOS Simulator (iPhone 17), build an unsigned archive for devices |
| VICE comparison (macOS) | `macos-26` or the self-hosted Mac, Xcode 26.6 | install VICE with Homebrew, then run the tools' tests, which run every exported program in VICE and compare its screen with the renderer's |
| App Store listing (Linux) | `ubuntu-latest` | check `appstore/listing.toml` offline: required fields, App Store Connect's lengths, addresses ([RELEASE.md](RELEASE.md)) |
| Benchmark with image64 (macOS) | `macos-26` or the self-hosted Mac, Xcode 26.6 | after the Linux job: build a fixed version of [image64](https://github.com/nschneir/image64) and run the quality benchmark with it as a baseline. It never fails the run: its scores are for comparison |

If the app tests fail, the job keeps the `.xcresult` bundle as a download on the run page. Pass or fail, it keeps pictures of the camera screen's controls in each state, on an iPhone 17 upright and sideways, and of every element of the skin, as the `Screens` download: `ScreenshotTests` draws them as the app does. That is how to see the screen without a Mac, though the test's renderer leaves out what UIKit draws, such as Share's menu and the mode strip, and the TV stays dark. If the VICE comparison fails, its job keeps the screens that differ, VICE's and the renderer's, as a download. The quality benchmark always keeps its page, with every picture next to its photo, and adds its scores to the run's summary.

Now and then a `macos-26` runner has no iPhone 17 simulator, and the app job stops before any test runs, with "Unable to find a device matching the provided destination specifier". Running the job again, or the next push, gets another runner.

The benchmark's photos come from a personal website that sometimes refuses requests. The Linux job downloads them once and keeps them in the Actions cache, saved only when complete, and readable on macOS too, which is why it installs zstd. The cache key follows `Tools/Benchmark/photos.txt`.

When changing the Swift version, update it in three places: the container image in `ci.yml`, `SWIFT_VERSION` in `.claude/hooks/session-start.sh`, and the Xcode version (`DEVELOPER_DIR`) in `ci.yml`. The self-hosted Mac's virtual machine then needs the new Xcode too.

## The self-hosted Mac

The macOS jobs, CI's and TestFlight's, can run on the owner's Mac instead of GitHub's `macos-26` runners. [Tartelet](https://github.com/shapehq/tartelet) runs them there in virtual machines it starts with [Tart](https://tart.run): a fresh copy of one virtual machine for each job, deleted once the job ends.

The repository variable `MACOS_RUNNER` (Settings → Secrets and variables → Actions → Variables) chooses where they run:

- set to `tartelet`, the label Tartelet gives its runners, they run on the Mac
- unset, they run on `macos-26`

Pull requests from forks always run on GitHub's runners: the repository is public, and the Mac would run a stranger's code.

While the variable is set, the macOS jobs wait for the Mac. If they stay queued, it is asleep or Tartelet is stopped; unsetting the variable sends later runs back to GitHub.

### The virtual machine

It has what the workflows expect of GitHub's image:

- Cirrus Labs' `ghcr.io/cirruslabs/macos-tahoe-base`, which has Homebrew and the user `admin` (password `admin`), with automatic login, Remote Login and passwordless sudo. A virtual machine can't run a newer macOS than the Mac it runs on.
- Xcode 26.6 at `/Applications/Xcode_26.6.app`, the path in `DEVELOPER_DIR`, with its licence accepted (`sudo xcodebuild -license accept`), `sudo xcodebuild -runFirstLaunch` run, and the iOS simulator (`xcodebuild -downloadPlatform iOS`), which comes with the iPhone 17 the app tests use.
- From Homebrew: `xcbeautify`; `xcodegen` and `vice`, which the jobs would otherwise install on every run; and `zstd` and `gnu-tar`, without which the Actions cache can't read the photos the Linux job keeps.

It doesn't need the runner: Tartelet installs and registers one in each copy. Give it enough memory for Xcode and the Simulator, about 12 GB, and let Tartelet run two at once, the most Apple allows, so that a run's three macOS jobs don't all wait for one another.

### Tartelet's settings

- Virtual machine: the one above, with the SSH login `admin` and password `admin`.
- GitHub runner: the scope Repository, for this repository, through a GitHub App installed on the owner's account for this repository only. The App needs the repository permissions Administration (read and write) and Metadata (read-only).

Tartelet logs to `~/Library/Application Support/dk.shape.Tartelet/Logs`. Whatever goes wrong while it sets up a runner, it ends with "Failed establishing SSH connection": the lines before that one say what failed, such as "The GitHub app has not been installed".

## Claude Code on the web

`.claude/hooks/session-start.sh` runs when a web session starts. It installs Swift 6.3.3 from swift.org into `/opt/swift`, after checking its signature, and cc65 from Ubuntu's packages. The download is about 1 GB and takes under a minute. The session can then build, lint and test `C64Core` and the tools, and assemble the display programs; the iOS app itself is built by CI.

VICE takes minutes to build, so the hook leaves it out. `Tools/install-vice.sh` builds `x64sc` without a user interface into `/opt/vice` when a session needs the VICE comparison. It downloads the same release as Homebrew's from SourceForge and checks its SHA-256.

## TestFlight

`.github/workflows/testflight.yml` uploads a build to TestFlight. It runs in two cases:
- when started by hand, from the Actions tab (TestFlight → Run workflow)
- when a pushed commit's message starts with `[testflight]`, e.g. `[testflight] Tweak the palette`. The marker anywhere else in a message, such as a commit body or a squash merge's list of commits, does not count.

It can upload to two App Store Connect records:

| Record | Bundle ID | Name on the home screen | Used for |
|---|---|---|---|
| Dev app | `com.camerac64.dev` | C64 Dev | Everyday TestFlight builds. The default, and the only target of `[testflight]` pushes. |
| Release app | `com.camerac64` | Camera C64 | Builds meant for App Review. Chosen with `app: release` in a manual run. |

The dev app exists because the release record has been "removed from sale" since the legacy app, and TestFlight cannot install builds of an app in that state. It fails with "The requested app is not available or does not exist".

Each run:

1. It checks that the signing settings exist, and names any that are missing.
2. It builds an **unsigned** archive. The version comes from `MARKETING_VERSION` in `project.yml`. The build number is the UTC date followed by the workflow's run number (e.g. `20260926003`). App Store Connect requires each build number to be higher than every earlier upload to a record, and the release record's last one, from 2018, was `20180325001`.
3. It exports the archive with the App Store Connect API key. Apple's cloud-managed signing supplies the distribution certificate and the App Store provisioning profile, and `xcodebuild` uploads the result.

The archive is left unsigned on purpose. Signing it on CI makes Xcode create a new development certificate through the API key on every run, until Apple's certificate limit stops the job.

If the export fails with "Unable to process request - PLA Update available", then "No profiles for 'com.camerac64.dev' were found", Apple has updated the Program License Agreement, and signing stops until the account holder accepts it, on developer.apple.com or in App Store Connect. Then run the workflow again.

After an upload, App Store Connect takes a few minutes to process the build. It then appears under TestFlight, where internal testers can install it with the TestFlight app. The app icon is a placeholder for now.

Builds of the dev app, like debug builds, show Settings → Development → Speed Benchmark: it times each stage of a viewfinder frame on the phone, and shares the results as text (plan, section 10). They also show CRT Tuning, which puts sliders for the CRT layer's look below the TV on the camera screen. Copy puts their values on the clipboard, to be sent and made the standard look (`CRT.standard`).

The App Store listing workflow, `.github/workflows/appstore.yml`, uses the same API key to send `appstore/listing.toml` to App Store Connect, on a commit starting with `[appstore]` ([RELEASE.md](RELEASE.md)).

### Setting up the dev app

1. On developer.apple.com → Certificates, Identifiers & Profiles → Identifiers, register an App ID with the explicit bundle ID `com.camerac64.dev`. It needs no capabilities.
2. In App Store Connect → Apps → + → New App, create an iOS app with that bundle ID. The name must be unique on the App Store, for example "Camera C64 Dev".
3. After the first upload, add the build to an internal testing group in the app's TestFlight tab.

### Settings it needs

Under the repository's Settings → Secrets and variables → Actions:

- **Secrets**:
  - `ASC_KEY_ID` and `ASC_ISSUER_ID`: from App Store Connect → Users and Access → Integrations → App Store Connect API → Team Keys.
  - `ASC_KEY_P8`: the contents of the key's `.p8` file, which can only be downloaded once.
  - The key must have the **Admin** role; cloud signing fails with other roles.
- **`DEVELOPMENT_TEAM`**, as a variable or a secret: the Team ID from developer.apple.com → Membership.

The `DIST_CERT_P12_BASE64` and `DIST_CERT_PASSWORD` secrets are not used: cloud signing replaced them. They can stay as a fallback in case cloud signing ever stops working, or be deleted, with the certificate revoked on developer.apple.com.
