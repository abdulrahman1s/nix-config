import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from steam_updates import cli, steam, updates, vdf, view


def encode_appinfo(apps):
    """Build a v29 appinfo.vdf: entries with string-table keys, then the table."""
    keys = []

    def key(name):
        if name not in keys:
            keys.append(name)
        return struct.pack("<i", keys.index(name))

    def kv(node):
        out = b""
        for name, value in node.items():
            if isinstance(value, dict):
                out += b"\x00" + key(name) + kv(value)
            elif isinstance(value, int):
                out += b"\x02" + key(name) + struct.pack("<i", value)
            else:
                out += b"\x01" + key(name) + value.encode() + b"\0"
        return out + b"\x08"

    body = b""
    for appid, info in apps.items():
        blob = kv({"appinfo": info})
        header = struct.pack("<IIQ20sI20s", 2, 0, 0, b"\0" * 20, 1, b"\0" * 20)
        body += struct.pack("<II", appid, len(header) + len(blob)) + header + blob
    body += struct.pack("<I", 0)
    table_offset = 16 + len(body)
    table = struct.pack("<I", len(keys)) + b"".join(k.encode() + b"\0" for k in keys)
    return struct.pack("<IIq", 0x07564429, 1, table_offset) + body + table


def app_info(name, buildid, depots, kind="Game"):
    info = {
        "common": {"name": name, "type": kind},
        "depots": {
            depot: {"manifests": {"public": {"gid": gid, "size": "100", "download": "50"}}}
            for depot, gid in depots.items()
        },
    }
    info["depots"]["branches"] = {"public": {"buildid": buildid}}
    return info


def manifest(appid, name, buildid, depots, flags="4"):
    return {
        "AppState": {
            "appid": str(appid),
            "name": name,
            "StateFlags": flags,
            "installdir": name,
            "buildid": str(buildid),
            "ScheduledAutoUpdate": "0",
            "BytesToDownload": "0",
            "TargetBuildID": str(buildid),
            "AutoUpdateBehavior": "0",
            "InstalledDepots": {d: {"manifest": g, "size": "90"} for d, g in depots.items()},
            "MountedConfig": {"BetaKey": "public"},
        }
    }


class SteamFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.root = base / "Steam"
        self.extra = base / "Library"
        (self.root / "steamapps").mkdir(parents=True)
        (self.root / "appcache").mkdir()
        (self.extra / "steamapps").mkdir(parents=True)
        (self.root / "steamapps/libraryfolders.vdf").write_text(vdf.dumps({
            "libraryfolders": {
                "0": {"path": str(self.root), "apps": {}},
                "1": {"path": str(self.extra), "apps": {}},
                "2": {"path": str(base / "unmounted"), "apps": {}},
            }
        }))
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(base / "state")})
        env.start()
        self.addCleanup(env.stop)
        closed = mock.patch.object(steam, "steam_running", return_value=False)
        closed.start()
        self.addCleanup(closed.stop)

    def write_appinfo(self, apps):
        (self.root / "appcache/appinfo.vdf").write_bytes(encode_appinfo(apps))

    def write_manifest(self, library, data):
        path = library / f"steamapps/appmanifest_{data['AppState']['appid']}.acf"
        path.write_text(vdf.dumps(data))
        return path

    def game(self, appid):
        return steam.installed_games(self.root)[str(appid)]


class VdfTests(unittest.TestCase):
    def test_text_round_trip_with_escapes(self):
        data = {"A": {"path": 'C:\\Games\\"x"', "n": {"k": "v"}}}
        self.assertEqual(vdf.loads(vdf.dumps(data)), data)

    def test_appinfo_v29(self):
        with tempfile.NamedTemporaryFile() as f:
            f.write(encode_appinfo({70: app_info("Half-Life", 200, {"1": "111"})}))
            f.flush()
            info = vdf.AppInfo(f.name)
        self.assertIn(70, info)
        self.assertIsNone(info.get(71))
        self.assertEqual(info.get(70)["depots"]["branches"]["public"]["buildid"], 200)


class UpdateTests(SteamFixture):
    def test_deny_fakes_latest_and_allow_restores_exactly(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111", "3": "333"})})
        path = self.write_manifest(self.extra, manifest(70, "Half-Life", 100, {"1": "011", "3": "033"}, flags="6"))
        os.chmod(path, 0o755)  # Steam's own manifests are 0755
        original = path.read_bytes()
        appinfo = vdf.AppInfo(self.root / "appcache/appinfo.vdf")

        with updates.locked_state() as data:
            updates.deny(self.game(70), appinfo, data["denied"])
        state = steam.read_manifest(path)["AppState"]
        self.assertEqual(state["buildid"], "200")
        self.assertEqual(state["TargetBuildID"], "200")
        self.assertEqual(state["StateFlags"], "4")
        self.assertEqual(state["AutoUpdateBehavior"], "1")
        self.assertEqual(state["InstalledDepots"]["1"]["manifest"], "111")
        self.assertEqual(state["InstalledDepots"]["3"]["manifest"], "333")
        self.assertEqual(path.stat().st_mode & 0o777, 0o444)
        self.assertEqual(view.rows(self.root)[0].status, "Update hidden (installed 100)")

        with updates.locked_state() as data:
            updates.allow(self.game(70), data["denied"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        self.assertEqual(updates.read_state()["denied"], {})

    def test_depot_only_update_shows_as_hidden(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111"})})
        self.write_manifest(self.root, manifest(70, "Half-Life", 200, {"1": "011"}))
        cli.apply_changes(self.root, deny=[self.game(70)], log=lambda _m: None)
        self.assertEqual(view.rows(self.root)[0].status, "Update hidden (installed 200)")

    def test_sync_hides_a_newer_build_and_keeps_real_state(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111"})})
        path = self.write_manifest(self.root, manifest(70, "Half-Life", 100, {"1": "011"}))
        cli.apply_changes(self.root, deny=[self.game(70)], log=lambda _m: None)

        # Steam learned of build 300 and flagged the game before exiting.
        self.write_appinfo({70: app_info("Half-Life", 300, {"1": "999"})})
        os.chmod(path, 0o644)
        data = steam.read_manifest(path)
        data["AppState"]["StateFlags"] = "6"
        path.write_text(vdf.dumps(data))
        self.assertTrue(view.rows(self.root)[0].status.startswith("Denied · new update"))

        with updates.locked_state() as data:
            changed = updates.sync(self.root, data["denied"], log=lambda _m: None)
        self.assertEqual(changed, ["Half-Life"])
        state = steam.read_manifest(path)["AppState"]
        self.assertEqual((state["buildid"], state["StateFlags"]), ("300", "4"))
        self.assertEqual(state["InstalledDepots"]["1"]["manifest"], "999")
        entry = updates.read_state()["denied"]["70"]
        self.assertEqual(entry["real"]["keys"]["buildid"], "100")
        self.assertEqual(entry["fake_buildid"], "300")

        with updates.locked_state() as data:
            self.assertEqual(updates.sync(self.root, data["denied"], log=lambda _m: None), [])

    def test_sync_adopts_a_real_update(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111"})})
        path = self.write_manifest(self.root, manifest(70, "Half-Life", 100, {"1": "011"}))
        cli.apply_changes(self.root, deny=[self.game(70)], log=lambda _m: None)
        # Steam really installed build 250 (say a verify), replacing the file.
        self.write_appinfo({70: app_info("Half-Life", 250, {"1": "250"})})
        path.unlink()
        self.write_manifest(self.root, manifest(70, "Half-Life", 250, {"1": "250"}))
        with updates.locked_state() as data:
            updates.sync(self.root, data["denied"], log=lambda _m: None)
        entry = updates.read_state()["denied"]["70"]
        self.assertEqual(entry["real"]["keys"]["buildid"], "250")
        self.assertEqual(entry["real"]["depots"]["1"]["manifest"], "250")

    def test_refuses_while_steam_runs_or_is_busy(self):
        self.write_appinfo({70: app_info("Half-Life", 200, {"1": "111"})})
        self.write_manifest(self.root, manifest(70, "Half-Life", 100, {"1": "011"}, flags=str(4 | 1048576)))
        appinfo = vdf.AppInfo(self.root / "appcache/appinfo.vdf")
        with self.assertRaisesRegex(updates.UpdateError, "busy"):
            updates.deny(self.game(70), appinfo, {})
        with mock.patch.object(steam, "steam_running", return_value=True):
            with self.assertRaisesRegex(updates.UpdateError, "running"):
                updates.deny(self.game(70), appinfo, {})

    def test_shared_depot_and_missing_branch(self):
        shared = app_info("Redist", 5, {"228988": "777"}, kind="Config")
        game = app_info("Game", 200, {"1": "111"})
        game["depots"]["228988"] = {"depotfromapp": "228980"}
        self.write_appinfo({10: game, 228980: shared})
        self.write_manifest(self.root, manifest(10, "Game", 100, {"1": "011", "228988": "070"}))
        latest = updates.latest_build(vdf.AppInfo(self.root / "appcache/appinfo.vdf"), self.game(10))
        self.assertEqual(latest.depots["228988"], ("777", "100"))

        beta = manifest(11, "Beta", 100, {"1": "011"})
        beta["AppState"]["MountedConfig"]["BetaKey"] = "experimental"
        self.write_manifest(self.root, beta)
        self.write_appinfo({10: game, 11: app_info("Beta", 200, {"1": "111"})})
        with self.assertRaisesRegex(updates.UpdateError, "experimental"):
            updates.latest_build(vdf.AppInfo(self.root / "appcache/appinfo.vdf"), self.game(11))

    def test_resolve_names(self):
        self.write_appinfo({})
        self.write_manifest(self.root, manifest(70, "Half-Life", 1, {}))
        self.write_manifest(self.root, manifest(220, "Half-Life 2", 1, {}))
        games = steam.installed_games(self.root)
        self.assertEqual([g.appid for g in cli.resolve(["half-life"], games)], ["70"])
        self.assertEqual([g.appid for g in cli.resolve(["220"], games)], ["220"])
        with self.assertRaises(SystemExit):
            cli.resolve(["half"], games)


if __name__ == "__main__":
    unittest.main()
