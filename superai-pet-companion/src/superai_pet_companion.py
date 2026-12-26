"""Pure-stdlib SuperAI Pet Companion engine (virtual pet state machine & wallet ledger).

Clean-room Python 3.12 implementation with zero external assets or dependencies:
- 8-state virtual companion machine (idle, walk, snack, play, nap, busy, chatter, dragged).
- Energy, hunger (fullness), mood, affinity decay & tick simulation with XP/leveling.
- Snack/toy catalog, inventory management, and virtual coin wallet ledger.
- Context-aware bilingual EN/ZH chatter bubble generator.
- Host agent work-status mirroring (earns coins on completed tasks).
- Viewport bounds clamping & facing direction physics.
- Optional JSON persistence snapshot.
- MCP-style TOOL_SPEC, handle_tool(name, arguments), and CLI main(argv).
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PLUGIN_ID = "superai-pet-companion"
PLUGIN_VERSION = "1.0.0"

PET_STATES: tuple[str, ...] = ("idle", "walk", "snack", "play", "nap", "busy", "chatter", "dragged")
WORK_STATUSES: tuple[str, ...] = ("idle", "running", "completed", "paused")
FACING_DIRS: tuple[str, ...] = ("left", "right")

ITEM_CATALOG: dict[str, dict[str, Any]] = {
    "matcha_biscuit": {
        "name_en": "Matcha Biscuit",
        "name_zh": "抹茶饼干",
        "kind": "snack",
        "cost": 12,
        "hunger": 22,
        "energy": 8,
        "mood": 6,
        "affinity": 3,
    },
    "star_bento": {
        "name_en": "Orbit Bento",
        "name_zh": "星轨便当",
        "kind": "snack",
        "cost": 25,
        "hunger": 45,
        "energy": 18,
        "mood": 12,
        "affinity": 6,
    },
    "energy_berry": {
        "name_en": "Mint Berry",
        "name_zh": "薄荷浆果",
        "kind": "snack",
        "cost": 15,
        "hunger": 12,
        "energy": 28,
        "mood": 8,
        "affinity": 3,
    },
    "logic_puzzle": {
        "name_en": "Logic Cube",
        "name_zh": "逻辑魔方",
        "kind": "toy",
        "cost": 18,
        "hunger": -6,
        "energy": -10,
        "mood": 26,
        "affinity": 8,
    },
    "plush_ball": {
        "name_en": "Bounce Orb",
        "name_zh": "弹力光球",
        "kind": "toy",
        "cost": 10,
        "hunger": -4,
        "energy": -8,
        "mood": 18,
        "affinity": 5,
    },
}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def clamp_viewport_position(
    x: float,
    y: float,
    *,
    viewport_width: float = 1280.0,
    viewport_height: float = 720.0,
    pet_size: float = 96.0,
    margin: float = 12.0,
    vx: float = 0.0,
    vy: float = 0.0,
) -> dict[str, Any]:
    """Clamp floating pet coordinates inside viewport bounds and infer facing direction."""
    if viewport_width <= 0 or viewport_height <= 0:
        raise ValueError("Viewport dimensions must be > 0.")
    if pet_size < 0 or margin < 0:
        raise ValueError("pet_size and margin must be >= 0.")
    min_x = margin
    min_y = margin
    max_x = max(min_x, viewport_width - pet_size - margin)
    max_y = max(min_y, viewport_height - pet_size - margin)
    nx = _clamp(x + vx, min_x, max_x)
    ny = _clamp(y + vy, min_y, max_y)
    clamped = (nx != x + vx) or (ny != y + vy)
    facing = "right" if vx > 0.5 else "left" if vx < -0.5 else None
    return {
        "x": round(nx, 2),
        "y": round(ny, 2),
        "clamped": clamped,
        "facing": facing,
        "bounds": {"min_x": min_x, "min_y": min_y, "max_x": max_x, "max_y": max_y},
    }


class PetCompanionEngine:
    """Stateful virtual desktop companion pet with wallet ledger and persistence."""

    def __init__(self, name: str = "Kubo", state_path: Path | None = None) -> None:
        self._state_path = state_path
        self._data: dict[str, Any] = {
            "name": name,
            "state": "idle",
            "work_status": "idle",
            "facing": "right",
            "x": 280.0,
            "y": 140.0,
            "energy": 82.0,
            "hunger": 74.0,
            "mood": 86.0,
            "affinity": 35.0,
            "xp": 40,
            "level": 1,
            "coins": 120,
            "inventory": {"matcha_biscuit": 2, "plush_ball": 1},
            "ledger": [
                {"at": self._now_iso(), "kind": "grant", "delta": 120, "balance": 120, "reason": "starter_allowance"}
            ],
            "last_chatter": {"zh": "库宝已就位，今天一起高效推进！", "en": "Kubo is online and ready to help!"},
            "elapsed_minutes": 0,
        }
        if self._state_path and self._state_path.exists():
            self._load()

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def _load(self) -> None:
        if not self._state_path:
            return
        loaded = json.loads(self._state_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            self._data.update(loaded)

    def _save(self) -> None:
        if not self._state_path:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        self._state_path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _record_coins(self, delta: int, kind: str, reason: str) -> None:
        self._data["coins"] = int(self._data["coins"]) + int(delta)
        self._data["ledger"].append({
            "at": self._now_iso(),
            "kind": kind,
            "delta": int(delta),
            "balance": self._data["coins"],
            "reason": reason,
        })
        if len(self._data["ledger"]) > 100:
            self._data["ledger"] = self._data["ledger"][-100:]

    def _gain_xp(self, amount: int) -> bool:
        self._data["xp"] = int(self._data["xp"]) + max(0, amount)
        leveled = False
        while self._data["xp"] >= self._data["level"] * 100:
            self._data["xp"] -= self._data["level"] * 100
            self._data["level"] += 1
            self._record_coins(20, "level_bonus", f"level_{self._data['level']}")
            leveled = True
        return leveled

    def _apply_deltas(self, *, energy: float = 0.0, hunger: float = 0.0, mood: float = 0.0, affinity: float = 0.0) -> None:
        self._data["energy"] = round(_clamp(self._data["energy"] + energy), 1)
        self._data["hunger"] = round(_clamp(self._data["hunger"] + hunger), 1)
        self._data["mood"] = round(_clamp(self._data["mood"] + mood), 1)
        self._data["affinity"] = round(_clamp(self._data["affinity"] + affinity), 1)

    def generate_chatter(self, topic: str = "") -> dict[str, Any]:
        """Generate a context-aware bilingual chatter bubble."""
        state = self._data["state"]
        hunger = self._data["hunger"]
        energy = self._data["energy"]
        mood = self._data["mood"]
        low_topic = topic.strip().lower()

        if hunger < 25:
            msg = {"zh": "肚子有点咕咕叫，来块抹茶饼干吧？", "en": "Tummy feels empty — maybe a matcha biscuit?"}
        elif energy < 25 and state != "nap":
            msg = {"zh": "电量偏低，让我小憩一会儿恢复精神～", "en": "Battery is low — a short nap would recharge me!"}
        elif state == "busy":
            msg = {"zh": "正在陪你专注执行任务，加油！", "en": "Mirroring your focus while the task runs!"}
        elif state == "nap":
            msg = {"zh": "Zzz… 正在充电中，别忘了伸个懒腰。", "en": "Zzz... recharging quietly. Don't forget to stretch."}
        elif state == "play":
            msg = {"zh": "太开心了，再玩一回合！", "en": "That was fun — let's play another round!"}
        elif state == "snack":
            msg = {"zh": "咔嚓咔嚓，能量满满！", "en": "Nom nom — feeling refreshed and energized!"}
        elif state == "dragged":
            msg = {"zh": "哇，带我飞去屏幕另一边啦！", "en": "Wheee — gliding to a new corner of the screen!"}
        elif "done" in low_topic or "finish" in low_topic:
            msg = {"zh": "任务完成！已为你记下奖励金币。", "en": "Task complete! Bonus coins logged in the wallet."}
        elif mood >= 85:
            msg = {"zh": "今天状态超棒，随时准备出发！", "en": "Mood is sparkling today — ready for anything!"}
        else:
            msg = {"zh": "慢慢来也没关系，我一直在这儿陪你。", "en": "Steady pace wins — I'm right here with you."}

        self._data["last_chatter"] = msg
        self._save()
        return {"ok": True, "state": state, "chatter": msg}

    def status(self) -> dict[str, Any]:
        """Return full companion snapshot, inventory, and recent wallet ledger."""
        snap = copy.deepcopy(self._data)
        snap["catalog"] = copy.deepcopy(ITEM_CATALOG)
        snap["ledger"] = snap["ledger"][-10:]
        snap["ok"] = True
        return snap

    def tick(self, minutes: int = 15) -> dict[str, Any]:
        """Advance virtual time and apply state-dependent vitals decay or recovery."""
        if minutes < 1 or minutes > 720:
            raise ValueError("minutes must be between 1 and 720.")
        steps = minutes / 15.0
        state = self._data["state"]
        if state == "nap":
            self._apply_deltas(energy=14 * steps, hunger=-3 * steps, mood=2 * steps)
        elif state == "busy":
            self._apply_deltas(energy=-7 * steps, hunger=-5 * steps, mood=-1 * steps)
        elif state == "walk":
            self._apply_deltas(energy=-4 * steps, hunger=-4 * steps, mood=2 * steps)
        elif state == "play":
            self._apply_deltas(energy=-6 * steps, hunger=-5 * steps, mood=5 * steps)
        else:
            self._apply_deltas(energy=-2 * steps, hunger=-3 * steps, mood=-1.5 * steps)
        self._data["elapsed_minutes"] = int(self._data["elapsed_minutes"]) + minutes
        chatter = self.generate_chatter()["chatter"]
        self._save()
        return {"ok": True, "minutes": minutes, "state": state, "energy": self._data["energy"], "hunger": self._data["hunger"], "mood": self._data["mood"], "chatter": chatter}

    def interact(self, action: str, item_id: str = "") -> dict[str, Any]:
        """Perform pat, feed, play, nap, wake, walk, or shop buy action."""
        act = action.strip().lower()
        leveled = False

        if act == "pat":
            self._data["state"] = "chatter"
            self._apply_deltas(mood=8, affinity=4, energy=-1)
            leveled = self._gain_xp(10)
            msg = self.generate_chatter()["chatter"]
        elif act == "walk":
            self._data["state"] = "walk"
            self._data["facing"] = "left" if self._data["facing"] == "right" else "right"
            self._apply_deltas(energy=-5, hunger=-4, mood=6, affinity=2)
            leveled = self._gain_xp(8)
            msg = {"zh": "在桌面边缘轻松散步中～", "en": "Taking a light stroll along the desktop edge!"}
            self._data["last_chatter"] = msg
        elif act == "nap":
            self._data["state"] = "nap"
            self._apply_deltas(energy=18, mood=4)
            msg = self.generate_chatter()["chatter"]
        elif act == "wake":
            self._data["state"] = "idle"
            self._apply_deltas(mood=3)
            msg = {"zh": "伸个懒腰，醒来啦！", "en": "Big stretch — wide awake now!"}
            self._data["last_chatter"] = msg
        elif act == "buy":
            item = ITEM_CATALOG.get(item_id)
            if item is None:
                raise KeyError(f"Item '{item_id}' not found.")
            cost = int(item["cost"])
            if self._data["coins"] < cost:
                return {"ok": False, "error": "insufficient_coins", "coins": self._data["coins"], "cost": cost}
            self._record_coins(-cost, "purchase", item_id)
            self._data["inventory"][item_id] = int(self._data["inventory"].get(item_id, 0)) + 1
            self._save()
            return {"ok": True, "action": "buy", "item_id": item_id, "coins": self._data["coins"], "inventory": dict(self._data["inventory"])}
        elif act in ("feed", "play"):
            wanted_kind = "snack" if act == "feed" else "toy"
            chosen = item_id
            if not chosen:
                for key, qty in self._data["inventory"].items():
                    if qty > 0 and ITEM_CATALOG.get(key, {}).get("kind") == wanted_kind:
                        chosen = key
                        break
            item = ITEM_CATALOG.get(chosen)
            if not chosen or item is None or item["kind"] != wanted_kind:
                return {"ok": False, "error": f"no_{wanted_kind}_available"}
            if int(self._data["inventory"].get(chosen, 0)) <= 0:
                return {"ok": False, "error": "item_out_of_stock", "item_id": chosen}
            self._data["inventory"][chosen] = int(self._data["inventory"][chosen]) - 1
            self._data["state"] = "snack" if act == "feed" else "play"
            self._apply_deltas(
                hunger=float(item["hunger"]),
                energy=float(item["energy"]),
                mood=float(item["mood"]),
                affinity=float(item["affinity"]),
            )
            leveled = self._gain_xp(18 if act == "play" else 12)
            msg = self.generate_chatter()["chatter"]
        else:
            raise ValueError(f"Unsupported interaction '{action}'.")

        self._save()
        return {
            "ok": True,
            "action": act,
            "state": self._data["state"],
            "leveled_up": leveled,
            "level": self._data["level"],
            "coins": self._data["coins"],
            "vitals": {
                "energy": self._data["energy"],
                "hunger": self._data["hunger"],
                "mood": self._data["mood"],
                "affinity": self._data["affinity"],
            },
            "inventory": dict(self._data["inventory"]),
            "chatter": msg,
        }

    def set_work_status(self, work_status: str, *, reward_coins: int = 15) -> dict[str, Any]:
        """Mirror host agent work state and reward coins upon completed runs."""
        ws = work_status.strip().lower()
        if ws not in WORK_STATUSES:
            raise ValueError(f"Unsupported work_status '{work_status}'. Expected one of: {', '.join(WORK_STATUSES)}")
        self._data["work_status"] = ws
        earned = 0
        if ws == "running":
            self._data["state"] = "busy"
            msg = self.generate_chatter()["chatter"]
        elif ws == "completed":
            self._data["state"] = "chatter"
            earned = max(0, int(reward_coins))
            if earned > 0:
                self._record_coins(earned, "work_reward", "agent_task_completed")
            self._apply_deltas(mood=10, affinity=4)
            self._gain_xp(25)
            msg = self.generate_chatter("done")["chatter"]
        elif ws == "paused":
            self._data["state"] = "nap"
            msg = self.generate_chatter()["chatter"]
        else:
            self._data["state"] = "idle"
            msg = self.generate_chatter()["chatter"]
        self._save()
        return {"ok": True, "work_status": ws, "state": self._data["state"], "earned_coins": earned, "coins": self._data["coins"], "chatter": msg}

    def move_to(
        self,
        x: float,
        y: float,
        *,
        vx: float = 0.0,
        vy: float = 0.0,
        viewport_width: float = 1280.0,
        viewport_height: float = 720.0,
        pet_size: float = 96.0,
        dragged: bool = True,
    ) -> dict[str, Any]:
        """Move companion within clamped viewport bounds and update facing."""
        res = clamp_viewport_position(
            x,
            y,
            viewport_width=viewport_width,
            viewport_height=viewport_height,
            pet_size=pet_size,
            vx=vx,
            vy=vy,
        )
        self._data["x"] = res["x"]
        self._data["y"] = res["y"]
        if res["facing"]:
            self._data["facing"] = res["facing"]
        if dragged:
            self._data["state"] = "dragged"
            res["chatter"] = self.generate_chatter()["chatter"]
        self._save()
        res["facing"] = self._data["facing"]
        res["state"] = self._data["state"]
        res["ok"] = True
        return res


TOOL_SPEC: list[dict[str, Any]] = [
    {
        "name": "pet_get_status",
        "description": "Return current companion state, vitals, XP/level, wallet coins, inventory, and recent ledger.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "pet_interact",
        "description": "Interact with the companion (pat, feed, play, nap, wake, walk, or buy snack/toy).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["pat", "feed", "play", "nap", "wake", "walk", "buy"]},
                "item_id": {"type": "string", "default": ""},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pet_tick",
        "description": "Advance virtual clock by minutes and simulate vitals decay or nap recovery.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "minutes": {"type": "integer", "minimum": 1, "maximum": 720, "default": 15},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "pet_mirror_work",
        "description": "Mirror host agent work status (idle, running, completed, paused) and award coins on completion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "work_status": {"type": "string", "enum": list(WORK_STATUSES)},
                "reward_coins": {"type": "integer", "minimum": 0, "maximum": 500, "default": 15},
            },
            "required": ["work_status"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pet_move_and_clamp",
        "description": "Update floating companion coordinates with drag velocity and viewport bounds clamping.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number"},
                "vx": {"type": "number", "default": 0},
                "vy": {"type": "number", "default": 0},
                "viewport_width": {"type": "number", "default": 1280},
                "viewport_height": {"type": "number", "default": 720},
                "pet_size": {"type": "number", "default": 96},
                "dragged": {"type": "boolean", "default": True},
            },
            "required": ["x", "y"],
            "additionalProperties": False,
        },
    },
    {
        "name": "pet_chatter",
        "description": "Generate a context-aware bilingual EN/ZH chatter bubble for the current pet state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "topic": {"type": "string", "default": ""},
            },
            "additionalProperties": False,
        },
    },
]

_DEFAULT_ENGINE = PetCompanionEngine()


def handle_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch an MCP tool call to the default PetCompanionEngine."""
    args = arguments if isinstance(arguments, dict) else {}
    if name == "pet_get_status":
        return _DEFAULT_ENGINE.status()
    if name == "pet_interact":
        return _DEFAULT_ENGINE.interact(action=str(args.get("action", "")), item_id=str(args.get("item_id", "")))
    if name == "pet_tick":
        return _DEFAULT_ENGINE.tick(minutes=int(args.get("minutes", 15)))
    if name == "pet_mirror_work":
        return _DEFAULT_ENGINE.set_work_status(
            work_status=str(args.get("work_status", "idle")),
            reward_coins=int(args.get("reward_coins", 15)),
        )
    if name == "pet_move_and_clamp":
        return _DEFAULT_ENGINE.move_to(
            x=float(args.get("x", 0)),
            y=float(args.get("y", 0)),
            vx=float(args.get("vx", 0)),
            vy=float(args.get("vy", 0)),
            viewport_width=float(args.get("viewport_width", 1280)),
            viewport_height=float(args.get("viewport_height", 720)),
            pet_size=float(args.get("pet_size", 96)),
            dragged=bool(args.get("dragged", True)),
        )
    if name == "pet_chatter":
        return _DEFAULT_ENGINE.generate_chatter(topic=str(args.get("topic", "")))
    raise ValueError(f"Unknown tool '{name}'.")


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint supporting --list-tools, --tool <name>, and --args '<json>'."""
    parser = argparse.ArgumentParser(prog=PLUGIN_ID, description="SuperAI Pet Companion CLI")
    parser.add_argument("--list-tools", action="store_true", help="Print MCP TOOL_SPEC as JSON")
    parser.add_argument("--tool", type=str, default="", help="Tool name to invoke")
    parser.add_argument("--args", type=str, default="{}", help="JSON object of tool arguments")
    parsed = parser.parse_args(argv)

    if parsed.list_tools:
        print(json.dumps({"plugin_id": PLUGIN_ID, "version": PLUGIN_VERSION, "tools": TOOL_SPEC}, ensure_ascii=False, indent=2))
        return 0
    if not parsed.tool:
        parser.print_help(sys.stderr)
        return 2
    try:
        args_obj = json.loads(parsed.args)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"invalid_json_args: {exc}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    if not isinstance(args_obj, dict):
        print(json.dumps({"error": "args_must_be_json_object"}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        result = handle_tool(parsed.tool, args_obj)
    except (KeyError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
