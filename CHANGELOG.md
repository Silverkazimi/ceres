# Changelog

## 1.19.0

- New work order: an order can be split over several own and rented buildings, by best, fastest or cheapest plan, with up to four orders in one approval.
- Repeat orders: earlier orders are checked against every queue and the stock and placed again together.
- A repeated order keeps its exact size, also with a minimum net amount.
- Every building remembers its own order settings in the browser.
- Rent settings: the fee, the limits and renting out can be changed for many buildings at once, and a smallest order can be set against tiny orders.

## 1.18.5

- Optional: with `CERES_SECOND_ADDRESS` set, the browser offers a second address when the usual one does not answer.

## 1.18.4

- A building under construction or being upgraded is treated as a building everywhere, and its Foreman keeps the level badge.

## 1.18.3

- A building under construction or being upgraded is found by the Structure filter.

## 1.18.2

- A building under construction is shown with its progress and the time left, and its workers stay visible.
- A signed building leaves Changes as soon as the game shows the construction.
- While a building is under construction, no second building or worksite can be signed for that plot.

## 1.18.1

- A Runi moves to another plot with one approval, and its removal is never signed twice.
- If a staged removal is outdated, only that change is taken out.
- The DEC wallet shows the surplus stake of each region.

## 1.18.0

This version brings together everything since 1.6.6.

- Staged changes are stored on the server and are the same on every device. Only one device can sign a staged change at a time. Staging needs a login.
- One login for every screen. A Keychain login lasts 2 days, a HiveAuth login as long as you allow in the app. Both survive a reload and closing the browser.
- New wallet on computers and phones: balances per region, swaps in both directions for every resource with a pool, sending every tradable land resource, moving resources between your own regions, and adding to a pool from one resource.
- SPS rewards can be claimed with one approval.
- New work order screen for every building product, in your own or a rented building, and Rent settings for your own buildings.
- Harvest shows ready, producing and queued work orders and claims completed ones together.
- One routing setup per account, stored on the server, now including the Land 1.99 resources.
- Building in a Box for Level 1 and Level 2 construction, Foreman fit in the plot editor, and tags for rented and delegated workers.
- Signing with HiveAuth is safer: a request that timed out is offered again only after the Hive history shows that it was not sent.
- Fewer pop-ups, and Ceres says so when it cannot reach the server.

## 1.6.6

- Keep the last plot columns visible when a Planning calculation fails.

## 1.6.5

- Closing a plot also closes its worker picker and restores the board header and sidebar.

## 1.6.4

- Complete the official public title icon sources.
- Repair offline browser fixtures for signing, routing, Planning and terrain controls.

## 1.6.3

- Fit compact desktop tables, keep large plot rosters stable while opening, and reuse cached idle cards when changing board modes.
- Improve splinter icon contrast, supply the public Grain icon source, and update browser checks for the current picker and signing flows.

## 1.6.2

- Fix acceptance of Fill Plot proposals and add Monster and Summoner filters.

## 1.6.1

- Fill more building slots with low-base-PP cards while targeting the current building and foreman cap.
- Add a Foreman filter and badge, and keep Boostable PP separate from worker tags.

## 1.6.0

- Set optional minimum and maximum worker base PP in Fill Plot.

## 1.5.22

- Fit board columns on compact desktop widths.
- Keep large worksite plot geometry stable during loading and reuse the worker cache across view changes.
- Repair browser coverage for the current picker and signing flows, and add an official public source for the Grain icon.

## 1.5.21

- Improve terrain badge and splinter icon contrast, including in the light and wood themes.
- Update browser coverage for terrain controls, plot reveal, Boostable PP, and worker staging.

## 1.5.20

- Improve terrain badge contrast and accessible picker filter names.
- Use the standard text sizes in work order totals and building harvest boxes.
- Repair offline work order and plot tests and keep private fixtures and Git history out of the public suite.

## 1.5.19

- Fix work order icon initialization in offline checks and remove a test for the retired Receipts screen.

## 1.5.18

- Show live work order queues and production progress in the building harvest box.
- Show resource costs and Time Crystals before signing, with territory colors for regions.
- Restrict work orders to each building's unlocked recipes and selected specialties.
- Use Active authority for new work orders and report the game's confirmation result.
- Center the harvest box text and keep the production icon and quantity visible.

## 1.5.17

- Align the building plot with the worksite scene, restore Boostable PP per worker and reduce the gap above picker cards.

## 1.5.16

- Show a single scrollable worker row in the building scene and keep the plot usable while the picker is open.

## 1.5.15

- Keep the selected plot visible while choosing workers or equipment, and restore the plot roster and slot focus on phones.

## 1.5.14

- Align the public version with the Ceres application version.
- Include building calculations and Harvest All. Harvest confirmation now handles empty split results.
- Report offline test results by Python version and browser shard in GitHub Actions.

## 1.0.1

- At window widths around 1290 px the board no longer opens as an empty table.
- A worker portrait whose last download attempt times out shows its named fallback instead of staying on "Preparing worker art…".
- When a plot opens, the splinter-affinity badges appear with the scene and are readable by screen readers; worker buttons still wait for the worker portraits.
- Tests follow the current screens: the Changes panel without a Prepare step, the worksite status pill, and the large-board checks on a synthetic 6,303-deed board that runs in CI.

## 1.0.0

First stable release of Ceres.

- Cards opens on the Market when no player is loaded, shows the player's avatar, and the Status filter takes one choice.
- Choosing a totem, title or power core always takes a free copy; Fill plot never reuses an item staged on another plot.
- HiveAuth sign-in always offers a way to a fresh QR code.
- Editor fixes: cap-absorbed moves no longer look like gains, an implausible plot capacity no longer freezes the board, dropdowns no longer close right after opening.
- CI runs the full non-browser suite and a required core browser suite; older review guards that do not match the current screens yet run in a separate, visible `browser-extended` job.

## 1.0.0-rc1

First public release candidate for Ceres.

- Land board with a worker picker, staged Changes and a signing screen for reviewing and signing supported actions.
- Wallet drawer with token swaps and SPS claims.
- `/cards` My cards collection with filters; Market/shop listings with cart and checkout; Combine and Find combinables; and My purchases.
- Optional Posting-key sign-in syncs staged changes and routing setup to a per-player saved space on the Ceres server (readable by the server operator, never holding keys). Without sign-in, these remain in the browser on that device.
- After each action, Ceres checks the available game and chain results. It reports the result when verified and keeps uncertain outcomes unresolved rather than presenting them as confirmed.
