""": Disconnect HiveAuth must not show while Keychain is the active wallet. Since 28 Dec 2026 no screen has a Disconnect button: the wallet belongs
to the login, and "Log out" in the account menu ends both."""
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "ceres" / "static"


def test_no_screen_offers_to_disconnect_a_wallet() -> None:
    for path in STATIC.glob("*.js"):
        assert "data-wallet-disconnect" not in path.read_text(encoding="utf-8"), path.name


def test_logging_out_forgets_the_phone_connection() -> None:
    assert "forgetWallet(" in (STATIC / "account-space.js").read_text(encoding="utf-8")
