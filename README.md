# Ceres

Ceres is a local-first companion for Splinterlands Land and cards. It shows a live Land board, helps plan changes, and provides card collection and market tools. It runs on your computer by default; you choose when to connect a wallet and sign an action.

## What you can do

- View plots, workers, worksites and harvest information on the Land board. Pick workers and stage Land changes, then review them on the Changes signing screen.
- Open the wallet from the DEC button in the header: see your balances per region, swap in both directions, send resources to another player or between your own regions, add to a pool and claim SPS.
- Use **My cards** at `/cards` to browse your collection with filters. Explore the **Market/shop**, add listings to a cart and review checkout; combine cards, find combinable sets, and review **My purchases**. Checkout signing depends on the server configuration: by default it is limited to the account selected with `--player`; `CERES_MARKET_BUY=on` enables it for everyone.
- Sign supported transactions with Hive Keychain or HiveAuth. Ceres does not hold your Hive private keys; HiveAuth session credentials are stored in your browser until expiry or disconnection. Ceres checks available game and chain results after signing. Some recovery paths need your attention; see the signing limitations in [SECURITY.md](SECURITY.md).

## Land 1.99

Ceres supports the building and resource update that Splinterlands calls Land 1.99.

- **See production and harvest.** View the new worksites and resources, check production on your plots, and collect available harvests with **Harvest All**.
- **Staff buildings.** Open a building plot to choose workers and equipment while keeping the roster in view. **Fill Plot** respects building and Foreman limits and lets you set optional minimum and maximum worker Base PP. The worker picker can filter for Monsters or Summoners.
- **Order any building product.** The **New work order** screen in Harvest places an order in your own or a rented building. **Rent settings** opens your own buildings to renters.
- **Place and track work orders.** Check recipe materials, food, and any Time Crystals before you sign. The available recipes reflect the building level and selected specialties. Use **Queue** to track production and claim completed output. Placing an order uses Active authority, and claiming uses Posting authority.

If you run Ceres yourself, enable Land 1.99 on the server with `CERES_LAND199=1 python3 -m ceres`. See [configuration](docs/CONFIGURATION.md), the [Ceres changelog](CHANGELOG.md), and the [Splinterlands Land update](https://docs.splinterlands.com/platform/release-notes/2026#id-2026-12-15).

## Your data and sign-in

**Without logging in:** Enter a Hive account name to view that player's Land board and cards. The optional `--player` command-line setting supplies a default account for API requests that omit one; it does not log you in. Staging changes, saving your routing setup and signing need a login.

**Logging in:** Choose Hive Keychain or HiveAuth and sign a short login message with your Hive Posting key; this sends no transaction and costs nothing. Your staged changes and routing setup are stored on the Ceres server you use, so every device logged in to the same account on that server shows the same ones, and only one device can sign a staged change at a time. A Keychain login lasts 2 days. A HiveAuth login lasts as long as you allow in the app, up to 1 month. Both survive a page reload, closing the browser and a server restart. **Log out** in the account menu ends the login without deleting your saved data.

Transaction signing is separate from login: each transaction still needs a wallet signature, and logging in does not bypass the server's action restrictions. The server stores saved-space data as readable JSON, so its operator can read it; your Hive private key stays in your wallet. Deleting saved server data requires a fresh Posting-key wallet signature, whether or not you are logged in. See [SECURITY.md](SECURITY.md) for details.

## Install and run

Requires Python 3.11 or newer (available as `python3`), Git and a browser. On Windows, use WSL. In a terminal:

```sh
git clone https://github.com/Silverkazimi/ceres.git
cd ceres
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-ceres.txt
python3 -m ceres
```

Open `http://127.0.0.1:27390/`. See [installation](docs/INSTALL.md) and [configuration](docs/CONFIGURATION.md) for more detail. See the [changelog](CHANGELOG.md) for what is on main and [GitHub Releases](https://github.com/Silverkazimi/ceres/releases) for tagged releases.

## Artwork

Ceres fetches game artwork from the official image source when it is first needed. Land artwork is kept in `ceres/static/assets/` in the local checkout; card artwork is cached under `~/.ceres/card-art/` by default. Artwork belongs to its owners and is not covered by this project's licence; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Support

For bugs and ideas, open an issue in this repository; see [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities through the private reporting channel described in [SECURITY.md](SECURITY.md).

## Security and licence

Ceres binds to your own machine by default. Read [SECURITY.md](SECURITY.md) before making it reachable from the internet. Ceres is licensed under MIT; see [LICENSE](LICENSE).
