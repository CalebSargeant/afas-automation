# CHANGELOG

<!-- version list -->

## v1.15.3 (2027-01-01)

### Bug Fixes

- **leave**: Skip a stretch AFAS counts no hours for
  ([#82](https://github.com/CalebSargeant/afas-automation/pull/82),
  [`3941501`](https://github.com/CalebSargeant/afas-automation/commit/3941501ba996750618b5ea6a148bdbd88e47c51b))


## v1.15.2 (2027-01-01)

### Bug Fixes

- **insite**: Pick a lookup's value from the open menu only
  ([#81](https://github.com/CalebSargeant/afas-automation/pull/81),
  [`9df4976`](https://github.com/CalebSargeant/afas-automation/commit/9df4976287ddc04ff86df8bdb253bbff54c913cc))


## v1.15.1 (2027-01-01)

### Bug Fixes

- **calendar**: Walk on from the week on screen instead of reloading per week
  ([#80](https://github.com/CalebSargeant/afas-automation/pull/80),
  [`7fc7c98`](https://github.com/CalebSargeant/afas-automation/commit/7fc7c9848761273fdada80e983e3c688010d0a7c))


## v1.15.0 (2027-01-01)

### Features

- **leave**: Book calendar leave in AFAS after a Slack approval
  ([#79](https://github.com/CalebSargeant/afas-automation/pull/79),
  [`14ca38e`](https://github.com/CalebSargeant/afas-automation/commit/14ca38e25fd17ddc36344d7c4800d21bb1747cd3))


## v1.14.0 (2027-01-01)

### Bug Fixes

- **explore**: Read lookup item labels from their shadow root
  ([#78](https://github.com/CalebSargeant/afas-automation/pull/78),
  [`caa322f`](https://github.com/CalebSargeant/afas-automation/commit/caa322f630800aca1e5f6dd99545cbf9edbe1ca3))

### Chores

- **deps**: Bump python ([#74](https://github.com/CalebSargeant/afas-automation/pull/74),
  [`57845a5`](https://github.com/CalebSargeant/afas-automation/commit/57845a53048b31064c7962cde6d9514d677020ae))

- **deps**: Bump the python-version group with 2 updates
  ([#75](https://github.com/CalebSargeant/afas-automation/pull/75),
  [`2ed182c`](https://github.com/CalebSargeant/afas-automation/commit/2ed182c64ef6e8c68f411d2dad8d8467a81a1b4f))

### Features

- **explore**: Log lookup items and masked page text
  ([#78](https://github.com/CalebSargeant/afas-automation/pull/78),
  [`caa322f`](https://github.com/CalebSargeant/afas-automation/commit/caa322f630800aca1e5f6dd99545cbf9edbe1ca3))


## v1.13.0 (2027-01-01)

### Chores

- **deps**: Bump playwright from 1.65.3 to 1.66.1
  ([#62](https://github.com/CalebSargeant/afas-automation/pull/62),
  [`f027891`](https://github.com/CalebSargeant/afas-automation/commit/f027891bd4a07c85a50bbe43bfe34910998002c5))

### Documentation

- Name the all-day leave marker in the rule tables
  ([#76](https://github.com/CalebSargeant/afas-automation/pull/76),
  [`b8e1414`](https://github.com/CalebSargeant/afas-automation/commit/b8e141497f9ce53f764da2b13d12bbf9e553954a))

### Features

- Read an all-day Leave/verlof event as leave
  ([#76](https://github.com/CalebSargeant/afas-automation/pull/76),
  [`b8e1414`](https://github.com/CalebSargeant/afas-automation/commit/b8e141497f9ce53f764da2b13d12bbf9e553954a))

### Testing

- Give the config fakes leave_prefixes
  ([#76](https://github.com/CalebSargeant/afas-automation/pull/76),
  [`b8e1414`](https://github.com/CalebSargeant/afas-automation/commit/b8e141497f9ce53f764da2b13d12bbf9e553954a))

- Pin leave prefix case, suffix and env config
  ([#76](https://github.com/CalebSargeant/afas-automation/pull/76),
  [`b8e1414`](https://github.com/CalebSargeant/afas-automation/commit/b8e141497f9ce53f764da2b13d12bbf9e553954a))


## v1.12.3 (2027-01-01)

### Bug Fixes

- Read the Outlook week header when the week spans New Year
  ([#73](https://github.com/CalebSargeant/afas-automation/pull/73),
  [`da78369`](https://github.com/CalebSargeant/afas-automation/commit/da783695cee3d17530cb2d90308552461a7f4c64))

### Chores

- **deps**: Bump the python-version group across 1 directory with 4 updates
  ([#61](https://github.com/CalebSargeant/afas-automation/pull/61),
  [`5be8bc7`](https://github.com/CalebSargeant/afas-automation/commit/5be8bc76d5bdd081c01529563fd502581c4b2624))

### Continuous Integration

- Build the image on a native arm64 runner
  ([#72](https://github.com/CalebSargeant/afas-automation/pull/72),
  [`4e454ca`](https://github.com/CalebSargeant/afas-automation/commit/4e454ca5c8aa9a363ba62a56a9831359b63c503e))


## v1.12.2 (2026-12-23)

### Bug Fixes

- An alert naming the photo does not count as the photo attached
  ([#71](https://github.com/CalebSargeant/afas-automation/pull/71),
  [`b0728a9`](https://github.com/CalebSargeant/afas-automation/commit/b0728a92fb772ddf514b9bf86c2e0cca171efc24))

- Find the receipt photo anywhere on the form
  ([#71](https://github.com/CalebSargeant/afas-automation/pull/71),
  [`b0728a9`](https://github.com/CalebSargeant/afas-automation/commit/b0728a92fb772ddf514b9bf86c2e0cca171efc24))

- Find the receipt photo anywhere on the form and give the upload longer
  ([#71](https://github.com/CalebSargeant/afas-automation/pull/71),
  [`b0728a9`](https://github.com/CalebSargeant/afas-automation/commit/b0728a92fb772ddf514b9bf86c2e0cca171efc24))


## v1.12.1 (2026-12-23)

### Bug Fixes

- Open the file chooser through the transparent input over the drop zone
  ([#70](https://github.com/CalebSargeant/afas-automation/pull/70),
  [`1b90bc7`](https://github.com/CalebSargeant/afas-automation/commit/1b90bc736eebd3deaf685684a47345e33237f246))


## v1.12.0 (2026-12-23)

### Features

- Take Slack clicks over in-cluster HTTP when another service holds the socket
  ([#69](https://github.com/CalebSargeant/afas-automation/pull/69),
  [`0925bf8`](https://github.com/CalebSargeant/afas-automation/commit/0925bf86f159482e3c88ff84452a106fb9c7e662))


## v1.11.4 (2026-12-23)

### Bug Fixes

- Upload the receipt photo through the form's own file chooser
  ([#68](https://github.com/CalebSargeant/afas-automation/pull/68),
  [`6750181`](https://github.com/CalebSargeant/afas-automation/commit/6750181d06a0a0f1ddc65bcef478b6144112e062))

- Word the attach failure for both steps it covers
  ([#68](https://github.com/CalebSargeant/afas-automation/pull/68),
  [`6750181`](https://github.com/CalebSargeant/afas-automation/commit/6750181d06a0a0f1ddc65bcef478b6144112e062))

### Testing

- Cover the attach failure when the form offers no chooser link
  ([#68](https://github.com/CalebSargeant/afas-automation/pull/68),
  [`6750181`](https://github.com/CalebSargeant/afas-automation/commit/6750181d06a0a0f1ddc65bcef478b6144112e062))


## v1.11.3 (2026-12-23)

### Bug Fixes

- Find the receipt photo by the file component's text
  ([#67](https://github.com/CalebSargeant/afas-automation/pull/67),
  [`0e114cc`](https://github.com/CalebSargeant/afas-automation/commit/0e114cc2eb8caffedb242c7ac9ea15f63eb22bdf))

- Find the receipt photo by the file component's text, and log what it shows when it can't
  ([#67](https://github.com/CalebSargeant/afas-automation/pull/67),
  [`0e114cc`](https://github.com/CalebSargeant/afas-automation/commit/0e114cc2eb8caffedb242c7ac9ea15f63eb22bdf))

- Match the photo only in file component text that changed
  ([#67](https://github.com/CalebSargeant/afas-automation/pull/67),
  [`0e114cc`](https://github.com/CalebSargeant/afas-automation/commit/0e114cc2eb8caffedb242c7ac9ea15f63eb22bdf))


## v1.11.2 (2026-12-20)

### Bug Fixes

- Say so when the receipt dedupe write fails, and test the ack order and OTC error (addresses review
  from nievah) ([#66](https://github.com/CalebSargeant/afas-automation/pull/66),
  [`1033335`](https://github.com/CalebSargeant/afas-automation/commit/10333359097a65c65ed017d05794042c3640f332))

- Send one verification code per sign-in, and ack receipts before the database
  ([#66](https://github.com/CalebSargeant/afas-automation/pull/66),
  [`1033335`](https://github.com/CalebSargeant/afas-automation/commit/10333359097a65c65ed017d05794042c3640f332))


## v1.11.1 (2026-12-19)

### Bug Fixes

- Create the schema when slackd starts, and say when a receipt is not saved
  ([#65](https://github.com/CalebSargeant/afas-automation/pull/65),
  [`e2d3b05`](https://github.com/CalebSargeant/afas-automation/commit/e2d3b05093880763a9946c64eff0887ba6644c5b))


## v1.11.0 (2026-12-19)

### Bug Fixes

- Date parking lines by Datum and never follow a redirect with the bot token
  ([#64](https://github.com/CalebSargeant/afas-automation/pull/64),
  [`e7dd1ba`](https://github.com/CalebSargeant/afas-automation/commit/e7dd1ba9962b42f315b665f5931adcfb74f63086))

### Features

- Claim parking receipts with their photo
  ([#64](https://github.com/CalebSargeant/afas-automation/pull/64),
  [`e7dd1ba`](https://github.com/CalebSargeant/afas-automation/commit/e7dd1ba9962b42f315b665f5931adcfb74f63086))


## v1.10.0 (2026-12-19)

### Bug Fixes

- Keep the query on followed explore links
  ([#63](https://github.com/CalebSargeant/afas-automation/pull/63),
  [`6beb6d8`](https://github.com/CalebSargeant/afas-automation/commit/6beb6d863b62c6e32e0a583292517f9eea74eb0c))

- Log the explored page with its query
  ([#63](https://github.com/CalebSargeant/afas-automation/pull/63),
  [`6beb6d8`](https://github.com/CalebSargeant/afas-automation/commit/6beb6d863b62c6e32e0a583292517f9eea74eb0c))

### Features

- Add read-only explore command and chart job
  ([#63](https://github.com/CalebSargeant/afas-automation/pull/63),
  [`6beb6d8`](https://github.com/CalebSargeant/afas-automation/commit/6beb6d863b62c6e32e0a583292517f9eea74eb0c))


## v1.9.1 (2026-12-16)

### Bug Fixes

- **store**: Retry a dropped connect before giving up
  ([#59](https://github.com/CalebSargeant/afas-automation/pull/59),
  [`29797c9`](https://github.com/CalebSargeant/afas-automation/commit/29797c9375da4d24f4a3ca347b2ba91f00400289))


## v1.9.0 (2026-12-15)

### Bug Fixes

- **ahead**: Say a drafted mismatch is still on the AFAS draft; mark a failed build failed
  ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))

### Documentation

- Describe claiming a month ahead ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))

- List the ahead command in the architecture table
  ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))

### Features

- Claim the rest of a month ahead from Slack
  ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))

- **chart**: Add BOOKING_WEEKDAYS and the ahead job
  ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))

### Testing

- **ahead**: Count only day claims now that a trip is a claim type
  ([#56](https://github.com/CalebSargeant/afas-automation/pull/56),
  [`ac29f1a`](https://github.com/CalebSargeant/afas-automation/commit/ac29f1a2a261cd6557be22e7aa877d1edc9c4e3f))


## v1.8.0 (2026-12-15)

### Bug Fixes

- A trip beside one already filed on its date is no longer in conflict
  ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))

### Documentation

- Describe trip claims and what the code assumes about their form
  ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))

### Features

- Add a trip from Slack ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))

- Claim business trips by the kilometre
  ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))

- **chart**: Add the trip settings and refuse trips without a form path
  ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))

### Testing

- **readback**: Read trips under the renamed Boekingsdatum header
  ([#55](https://github.com/CalebSargeant/afas-automation/pull/55),
  [`dd0f5c5`](https://github.com/CalebSargeant/afas-automation/commit/dd0f5c54b9f215d90cfb76b3c12b3d653dd705e0))


## v1.7.3 (2026-12-15)

### Bug Fixes

- **readback**: A failed trailing rewind never discards a completed read
  ([#58](https://github.com/CalebSargeant/afas-automation/pull/58),
  [`3a31eeb`](https://github.com/CalebSargeant/afas-automation/commit/3a31eebdf536f19f12503f00580845e994cf11b3))

- **readback**: Leave the claim list on its first page after reading it
  ([#58](https://github.com/CalebSargeant/afas-automation/pull/58),
  [`3a31eeb`](https://github.com/CalebSargeant/afas-automation/commit/3a31eebdf536f19f12503f00580845e994cf11b3))


## v1.7.2 (2026-12-15)

### Bug Fixes

- **readback**: Read the claim list now that AFAS calls the column Boekingsdatum
  ([#57](https://github.com/CalebSargeant/afas-automation/pull/57),
  [`4c3ac3f`](https://github.com/CalebSargeant/afas-automation/commit/4c3ac3fd71c482c290a380e8560f9ca310365ac5))

### Chores

- **deps**: Bump the python-version group across 1 directory with 4 updates
  ([#53](https://github.com/CalebSargeant/afas-automation/pull/53),
  [`5de9156`](https://github.com/CalebSargeant/afas-automation/commit/5de91566522203f5efb8a76ec9aa095e4bcbcb73))

### Documentation

- **insite**: Mark the row dialog label as unconfirmed
  ([#57](https://github.com/CalebSargeant/afas-automation/pull/57),
  [`4c3ac3f`](https://github.com/CalebSargeant/afas-automation/commit/4c3ac3fd71c482c290a380e8560f9ca310365ac5))


## v1.7.1 (2026-12-14)

### Bug Fixes

- **image**: Install libatomic1 for Playwright's Node driver
  ([#52](https://github.com/CalebSargeant/afas-automation/pull/52),
  [`673bc6f`](https://github.com/CalebSargeant/afas-automation/commit/673bc6f573b917f96741f1bc977baea64e5d86bb))

### Build System

- **deps**: Drop the unused websockets dependency
  ([`389ba33`](https://github.com/CalebSargeant/afas-automation/commit/389ba33f4ad103b2da10eb2e5d7faa88054f0f81))

### Chores

- Delete four unused symbols
  ([`5d0dc39`](https://github.com/CalebSargeant/afas-automation/commit/5d0dc39586b705833573378e3a8fb1dc64c839f0))

- **chart**: Stop rendering the unread HEADLESS key
  ([`ec86326`](https://github.com/CalebSargeant/afas-automation/commit/ec8632665ab752f6563a079a179e0a2f4fed4c3a))

- **deps**: Bump azure/setup-helm ([#41](https://github.com/CalebSargeant/afas-automation/pull/41),
  [`0ec8b72`](https://github.com/CalebSargeant/afas-automation/commit/0ec8b724cfa1d697d87ac111274dfc9ba39aa364))

- **deps**: Bump playwright from 1.64.1 to 1.65.3
  ([#52](https://github.com/CalebSargeant/afas-automation/pull/52),
  [`673bc6f`](https://github.com/CalebSargeant/afas-automation/commit/673bc6f573b917f96741f1bc977baea64e5d86bb))

- **deps**: Bump python ([#51](https://github.com/CalebSargeant/afas-automation/pull/51),
  [`df98b42`](https://github.com/CalebSargeant/afas-automation/commit/df98b42b881595e9d8b18bb7e324f071be1347fa))

- **entra**: Drop a self-assignment
  ([`42a7832`](https://github.com/CalebSargeant/afas-automation/commit/42a7832e2bf28036b1e20afa222b17489a7e4477))

### Continuous Integration

- Skip the test push run on dependabot branches
  ([#54](https://github.com/CalebSargeant/afas-automation/pull/54),
  [`b79f58e`](https://github.com/CalebSargeant/afas-automation/commit/b79f58e86e3daf22a2118526562dc1afa06b92e9))

### Refactoring

- Move work calendar holds out to family-care
  ([#49](https://github.com/CalebSargeant/afas-automation/pull/49),
  [`db6833f`](https://github.com/CalebSargeant/afas-automation/commit/db6833fa2612fe2ea35293e3a36a62539498d7f9))


## v1.7.0 (2026-12-06)

### Bug Fixes

- **jaaropgaaf**: Alert on a crash, match the year next to the word, take the page from the vault
  ([#48](https://github.com/CalebSargeant/afas-automation/pull/48),
  [`4a075be`](https://github.com/CalebSargeant/afas-automation/commit/4a075beb33b7ad57c018871998d2b67033bd93ee))

- **jaaropgaaf**: Say once in March when no link matches, let --list run after the file is in, name
  the tax pack on a kill ([#48](https://github.com/CalebSargeant/afas-automation/pull/48),
  [`4a075be`](https://github.com/CalebSargeant/afas-automation/commit/4a075beb33b7ad57c018871998d2b67033bd93ee))

### Features

- Fetch the yearly jaaropgaaf from InSite into a tax pack
  ([#48](https://github.com/CalebSargeant/afas-automation/pull/48),
  [`4a075be`](https://github.com/CalebSargeant/afas-automation/commit/4a075beb33b7ad57c018871998d2b67033bd93ee))

- List InSite's document links once a year until the page is set
  ([#48](https://github.com/CalebSargeant/afas-automation/pull/48),
  [`4a075be`](https://github.com/CalebSargeant/afas-automation/commit/4a075beb33b7ad57c018871998d2b67033bd93ee))


## v1.6.0 (2026-12-06)

### Bug Fixes

- **holds**: Read from midnight and record events already there
  ([#46](https://github.com/CalebSargeant/afas-automation/pull/46),
  [`c9380e2`](https://github.com/CalebSargeant/afas-automation/commit/c9380e22041dd8ec10cb084d31efbc734fe32337))

### Features

- Show family appointments as Busy in the work calendar
  ([#46](https://github.com/CalebSargeant/afas-automation/pull/46),
  [`c9380e2`](https://github.com/CalebSargeant/afas-automation/commit/c9380e22041dd8ec10cb084d31efbc734fe32337))


## v1.5.5 (2026-11-14)

### Bug Fixes

- **readback**: Page back to the first page before reading the claim list
  ([#40](https://github.com/CalebSargeant/afas-automation/pull/40),
  [`be6a085`](https://github.com/CalebSargeant/afas-automation/commit/be6a085fe79b3a84f8be8fa6169ab151ee4ddbc9))

### Build System

- **deps**: Bump playwright to 1.64.1 and the python-version group
  ([#37](https://github.com/CalebSargeant/afas-automation/pull/37),
  [`f6f6777`](https://github.com/CalebSargeant/afas-automation/commit/f6f677707b99699797c7128812ec2da39006271f))


## v1.5.4 (2026-11-11)

### Bug Fixes

- **readback**: Decide only from a claim list that holds every filed day
  ([#35](https://github.com/CalebSargeant/afas-automation/pull/35),
  [`fde88b8`](https://github.com/CalebSargeant/afas-automation/commit/fde88b8bab28d540d3d2ed3c0fc92def1eb5c557))

### Chores

- **deps**: Bump actions/setup-python
  ([#22](https://github.com/CalebSargeant/afas-automation/pull/22),
  [`d4c0a04`](https://github.com/CalebSargeant/afas-automation/commit/d4c0a047f54e141c946fc567ac6ae15572ea93e5))


## v1.5.3 (2026-11-09)

### Bug Fixes

- **build**: File a month on the 11th instead of the 28th
  ([#34](https://github.com/CalebSargeant/afas-automation/pull/34),
  [`8a05608`](https://github.com/CalebSargeant/afas-automation/commit/8a05608a5961d1e14c4745bbeb5c589755c8b3d3))


## v1.5.2 (2026-11-08)

### Bug Fixes

- **readback**: Wait for a page to settle before calling it the end of the list
  ([#33](https://github.com/CalebSargeant/afas-automation/pull/33),
  [`6c7cd50`](https://github.com/CalebSargeant/afas-automation/commit/6c7cd509efb49ae77bacb2ee4482da40e3e9930d))


## v1.5.1 (2026-11-08)

### Bug Fixes

- **owa**: Say what unparsed and stray calendar labels were
  ([#32](https://github.com/CalebSargeant/afas-automation/pull/32),
  [`a6fd1e8`](https://github.com/CalebSargeant/afas-automation/commit/a6fd1e840838c2f85ad2ae49415ca71f13b0f380))

### Documentation

- Describe the label shapes in the week log
  ([#32](https://github.com/CalebSargeant/afas-automation/pull/32),
  [`a6fd1e8`](https://github.com/CalebSargeant/afas-automation/commit/a6fd1e840838c2f85ad2ae49415ca71f13b0f380))

- Outlook refuses the sign-in from some networks
  ([#31](https://github.com/CalebSargeant/afas-automation/pull/31),
  [`e630ff1`](https://github.com/CalebSargeant/afas-automation/commit/e630ff1dedb3faf152c29b6870f6710c396c6a86))


## v1.5.0 (2026-11-08)

### Documentation

- Describe the per-job nodeSelector
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))

### Features

- Keep classify, build and submit going through a refused sign-in
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))

- Survive a refused sign-in, per-job nodeSelector, English Slack text
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))

- **chart**: Let a job set its own nodeSelector
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))

- **slack**: Post every message in English
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))

### Testing

- Assert the English text in the Postgres lifecycle tests
  ([#30](https://github.com/CalebSargeant/afas-automation/pull/30),
  [`61e3115`](https://github.com/CalebSargeant/afas-automation/commit/61e311541fc8950791d59a59166ea87ba6371ebc))


## v1.4.2 (2026-11-07)

### Bug Fixes

- **calendar**: Answer a sign-in Outlook asks for, and name the page each week was read from
  ([#29](https://github.com/CalebSargeant/afas-automation/pull/29),
  [`8a98242`](https://github.com/CalebSargeant/afas-automation/commit/8a9824277876aa5432477265f280db091b119aa4))

### Documentation

- **calendar**: _describe also names a page that read fine
  ([#29](https://github.com/CalebSargeant/afas-automation/pull/29),
  [`8a98242`](https://github.com/CalebSargeant/afas-automation/commit/8a9824277876aa5432477265f280db091b119aa4))


## v1.4.1 (2026-11-06)

### Bug Fixes

- Answer Entra's method picker with the verification code
  ([#28](https://github.com/CalebSargeant/afas-automation/pull/28),
  [`72da603`](https://github.com/CalebSargeant/afas-automation/commit/72da6032d16e0b4cacef64bd3df59f81743f387c))

### Documentation

- Say the submit click runs on the live portal
  ([#27](https://github.com/CalebSargeant/afas-automation/pull/27),
  [`c4344d2`](https://github.com/CalebSargeant/afas-automation/commit/c4344d265edcd1aa419c98f7a57a6c632f78daff))


## v1.4.0 (2026-11-04)

### Features

- File days that come after a month went in as a top-up
  ([#26](https://github.com/CalebSargeant/afas-automation/pull/26),
  [`a476d51`](https://github.com/CalebSargeant/afas-automation/commit/a476d516112f0ebaf602fb0bbc04b97ddc1562a6))


## v1.3.3 (2026-11-04)

### Bug Fixes

- Call days with no ledger row Niet vastgelegd on the card
  ([#25](https://github.com/CalebSargeant/afas-automation/pull/25),
  [`5f172f5`](https://github.com/CalebSargeant/afas-automation/commit/5f172f572ca3949a2000f323ef0ae9185e20cc46))

- Quiet wait behind the app's own draft, keep decided cards, fix handler logging
  ([#25](https://github.com/CalebSargeant/afas-automation/pull/25),
  [`5f172f5`](https://github.com/CalebSargeant/afas-automation/commit/5f172f572ca3949a2000f323ef0ae9185e20cc46))


## v1.3.2 (2026-11-01)

### Bug Fixes

- **calendar**: Reload once when the week header is missing
  ([#24](https://github.com/CalebSargeant/afas-automation/pull/24),
  [`118f3c1`](https://github.com/CalebSargeant/afas-automation/commit/118f3c13a8124131e0948cbbcdb87ee03ad22eb1))


## v1.3.1 (2026-11-01)

### Bug Fixes

- **classify**: Keep a decided day when the calendar read fails
  ([#23](https://github.com/CalebSargeant/afas-automation/pull/23),
  [`2f0c53b`](https://github.com/CalebSargeant/afas-automation/commit/2f0c53bf4efb54c214611f41636d82ef71648ffa))


## v1.3.0 (2026-11-01)

### Bug Fixes

- Close the gaps a review found in the claim path
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

- Make build dependable and prove claims against AFAS
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

- **ci**: Pin the image workflow back to a version that still has the file
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

- **insite**: Find periods the menu does not show, compare counts as numbers
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

### Chores

- **deps**: Bump the actions-version group across 1 directory with 2 updates
  ([#3](https://github.com/CalebSargeant/afas-automation/pull/3),
  [`5813a14`](https://github.com/CalebSargeant/afas-automation/commit/5813a14cae996fa228e66767a6ac7fe01b496ff7))

### Documentation

- Describe AFAS read-back, the daily build and alerts
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

- List read-back, alerts and submit in the module and workload tables
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))

### Features

- **build**: Read AFAS before and after every write, and alert on failure
  ([#21](https://github.com/CalebSargeant/afas-automation/pull/21),
  [`5c8f8b4`](https://github.com/CalebSargeant/afas-automation/commit/5c8f8b4321b8bc9c2bda3b9418d03708d557da08))


## v1.2.0 (2026-09-07)

### Bug Fixes

- **m365**: Https-only URLs, unique JSON-RPC ids, and degrade on an unknown block
  ([`52908b6`](https://github.com/CalebSargeant/afas-declaraties/commit/52908b665dc2da4004d1adf21dd7b8e41212c525))

- **m365**: Put the scanner marker on the line it reports
  ([`47ff5d6`](https://github.com/CalebSargeant/afas-declaraties/commit/47ff5d6211a0d3aec86e6390d1a8ccc7815db295))

- **m365_mcp**: Raise M365Error on response missing result key
  ([`8582891`](https://github.com/CalebSargeant/afas-declaraties/commit/85828918402cf55dd9ea8f7b506f7a34a816a28a))

### Features

- **calendar**: Read the calendar over the M365 MCP connector
  ([`7c5b704`](https://github.com/CalebSargeant/afas-declaraties/commit/7c5b7044fea5de285fe1fc7eccf6bf40557b7a7c))

### Testing

- **m365**: Cover the transport paths that decide loud versus silent
  ([`813db8a`](https://github.com/CalebSargeant/afas-declaraties/commit/813db8af1b209bb63ed519c6546b95fd1425d02d))


## v1.1.1 (2026-09-07)

### Bug Fixes

- **override**: Keep the verdict consistent with the claim, and dedupe corrections
  ([`4c1737d`](https://github.com/CalebSargeant/afas-declaraties/commit/4c1737d8aa58bd971586172672a89c9460bec594))


## v1.1.0 (2026-09-06)

### Bug Fixes

- **slackd**: Refresh the heartbeat on a timer, not on Slack traffic
  ([`32399df`](https://github.com/CalebSargeant/afas-declaraties/commit/32399dfddb834783df86978c6232b09da2e8dc2d))

### Features

- **submit**: Run submit on a schedule, and take the period from the approval
  ([`31fbb98`](https://github.com/CalebSargeant/afas-declaraties/commit/31fbb98248b9d1438f8918a50f8dd73eb94456de))


## v1.0.5 (2026-09-05)

### Bug Fixes

- **calendar**: Retry the week header, which re-renders asynchronously
  ([#8](https://github.com/CalebSargeant/afas-declaraties/pull/8),
  [`c23734f`](https://github.com/CalebSargeant/afas-declaraties/commit/c23734f78c75d9af0222fedeec4048032d49b214))


## v1.0.4 (2026-09-05)

### Bug Fixes

- **calendar**: Read the week actually on screen, and navigate to reach others
  ([#7](https://github.com/CalebSargeant/afas-declaraties/pull/7),
  [`4568b11`](https://github.com/CalebSargeant/afas-declaraties/commit/4568b1195b08f14704d3b34d5c47008f3d67dfce))


## v1.0.3 (2026-09-05)

### Bug Fixes

- **ci**: Allowlist TARGETPLATFORM in the Slack-id hygiene rule
  ([#6](https://github.com/CalebSargeant/afas-declaraties/pull/6),
  [`082fe0c`](https://github.com/CalebSargeant/afas-declaraties/commit/082fe0cca3e4ef7b2e4d3f41b3cce83dfaa861ce))

- **ci**: Name the bake target so the release promotes the right image
  ([#6](https://github.com/CalebSargeant/afas-declaraties/pull/6),
  [`082fe0c`](https://github.com/CalebSargeant/afas-declaraties/commit/082fe0cca3e4ef7b2e4d3f41b3cce83dfaa861ce))


## v1.0.2 (2026-09-05)

### Bug Fixes

- **ci**: Document the promote-not-rebuild image flow
  ([#5](https://github.com/CalebSargeant/afas-declaraties/pull/5),
  [`37d20fd`](https://github.com/CalebSargeant/afas-declaraties/commit/37d20fd2c29689176248d1963c5172d61e9321a8))

- **docker**: Skip the Chromium selftest on cross-built platforms
  ([#5](https://github.com/CalebSargeant/afas-declaraties/pull/5),
  [`37d20fd`](https://github.com/CalebSargeant/afas-declaraties/commit/37d20fd2c29689176248d1963c5172d61e9321a8))

### Documentation

- Record why direct pushes to main yield a release with no image
  ([#5](https://github.com/CalebSargeant/afas-declaraties/pull/5),
  [`37d20fd`](https://github.com/CalebSargeant/afas-declaraties/commit/37d20fd2c29689176248d1963c5172d61e9321a8))


## v1.0.1 (2026-09-05)

### Bug Fixes

- **ci**: Drop the concurrency block from the image workflow
  ([`f80b506`](https://github.com/CalebSargeant/afas-declaraties/commit/f80b5065c746804898e8903c6ed060ca6963cdc0))

- **ci**: Pin the image workflow to the reusable version the siblings run
  ([`5ba6864`](https://github.com/CalebSargeant/afas-declaraties/commit/5ba6864fbb8129e28108611e54ef3f8cf1aaf9f7))


## v1.0.0 (2026-09-05)

- Initial Release
