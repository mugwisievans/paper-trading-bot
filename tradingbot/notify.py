"""Telegram delivery for the daily run. Uses the Bot HTTP API directly (stdlib only).

Credentials live in secrets.toml (never in config.toml or code):

    [telegram]
    token = "123456:ABC..."
    chat_id = "123456789"
"""
from __future__ import annotations

import json
import math
import tomllib
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .paper import LiveView, PaperAccount, PaperRun

API = "https://api.telegram.org/bot{token}/{method}"
MAX_LEN = 4000  # Telegram limit is 4096 characters


@dataclass
class Telegram:
    token: str
    chat_id: str

    @classmethod
    def from_secrets(cls, root: Path) -> "Telegram | None":
        path = root / "secrets.toml"
        if not path.exists():
            return None
        t = tomllib.loads(path.read_text(encoding="utf-8")).get("telegram", {})
        if not t.get("token") or not str(t.get("chat_id", "")).strip():
            return None
        return cls(t["token"], str(t["chat_id"]).strip())

    def _call(self, method: str, data: bytes, content_type: str) -> dict:
        req = urllib.request.Request(API.format(token=self.token, method=method), data=data,
                                     headers={"Content-Type": content_type})
        with urllib.request.urlopen(req, timeout=30) as resp:
            out = json.load(resp)
        if not out.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {out}")
        return out

    def send_message(self, text: str) -> None:
        data = urllib.parse.urlencode({"chat_id": self.chat_id, "text": text[:MAX_LEN],
                                       "disable_web_page_preview": "true"}).encode()
        self._call("sendMessage", data, "application/x-www-form-urlencoded")

    def send_document(self, path: Path, caption: str = "") -> None:
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("chat_id", self.chat_id), ("caption", caption[:1000])):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{path.name}"\r\n'
                     f"Content-Type: text/markdown\r\n\r\n".encode() + path.read_bytes() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        self._call("sendDocument", b"".join(parts), f"multipart/form-data; boundary={boundary}")


def summary_text(date: str, view: LiveView, account: PaperAccount, run: PaperRun | None,
                 gate_line: str | None = None) -> str:
    start = account.cfg.account.starting_cash
    eq = account.broker.equity(view.marks)
    traded = set(account.cfg.symbols)
    ds = [d for d in view.decisions.values() if not math.isnan(d.rank_score)]
    tag = lambda d: f"{d.symbol} {d.rank_score:+.2f}" + ("" if d.symbol in traded else " 👀")
    buys = sorted((d for d in ds if d.signal == "BUY"), key=lambda d: d.rank_score, reverse=True)[:3]
    sells = sorted((d for d in ds if d.signal == "SELL"), key=lambda d: d.rank_score)[:3]

    lines = [f"📊 Trading sim — {date}",
             f"Fake account: ${eq:,.2f} ({eq / start - 1:+.1%} since start) · cash ${account.broker.cash:,.2f}"]
    lines.append(f"Level: {account.level}" + (" · 🛑 KILL SWITCH ON" if account.stopped else ""))
    if gate_line:
        lines.append(gate_line)
    if account.risk.state.halted:
        lines.append(f"🛑 RISK HALT: {account.risk.state.halt_reason}. Run `reset --halt-only` to resume.")
    if account.broker.positions:
        held = []
        for s, p in account.broker.positions.items():
            px = view.marks.get(s, p.avg_price)
            held.append(f"{s} {p.qty * px / p.cost - 1:+.1%}")
        lines.append("Holding: " + ", ".join(held))

    lines.append("")
    if run is None or run.skipped:
        lines.append("Trades today: none (already ran today)" if run and run.skipped else "Trades today: none")
    elif run.fills:
        lines.append("Trades today:")
        for f in run.fills:
            extra = "" if f.side == "BUY" else f", P&L ${f.pnl:+,.2f}"
            lines.append(f"  {'🟢' if f.side == 'BUY' else '🔴'} {f.side} {f.symbol} ${f.notional:,.2f} @ {f.price:,.2f}{extra}")
    else:
        lines.append("Trades today: none")

    lines.append("")
    lines.append("Top BUY: " + (", ".join(tag(d) for d in buys) or "none"))
    lines.append("Top SELL: " + (", ".join(tag(d) for d in sells) or "none"))

    warnings = [f"{d.symbol}: {d.note}" for d in view.decisions.values() if d.note]
    if run:
        warnings += [n for n in run.notes if not n.startswith("Already ran")]
        closed = sorted((set(view.decisions) & traded) - set(run.tradable))
        if closed and not run.skipped:
            warnings.append(f"Market closed, not traded: {', '.join(closed)}")
    if warnings:
        lines.append("")
        lines += [f"⚠️ {w}" for w in warnings]
    lines += ["", f"Trades: {', '.join(account.cfg.symbols)} · 👀 = watch-only", "Simulation only — no real money. Full brief attached."]
    return "\n".join(lines)


HELP = ("Commands:\n/stop — kill switch: no orders at all until /start\n/start — resume trading\n"
        "/status — level, kill switch, cash and holdings\n/help — this list")


def get_updates(tg: Telegram, offset: int, timeout: int = 0) -> list[dict]:
    q = urllib.parse.urlencode({"offset": offset, "timeout": timeout, "allowed_updates": '["message"]'})
    req = urllib.request.Request(API.format(token=tg.token, method="getUpdates") + "?" + q)
    with urllib.request.urlopen(req, timeout=timeout + 30) as resp:
        out = json.load(resp)
    return out.get("result", []) if out.get("ok") else []


def handle_commands(account: PaperAccount, tg: Telegram, timeout: int = 0) -> list[str]:
    """Apply /stop /start /status /help sent from the configured chat. Returns log lines."""
    log = []
    for u in get_updates(tg, account.tg_offset + 1 if account.tg_offset else 0, timeout):
        account.tg_offset = max(account.tg_offset, u["update_id"])
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != tg.chat_id:
            continue  # ignore anyone else who finds the bot
        cmd = (msg.get("text") or "").strip().split()[0].split("@")[0].lower() if msg.get("text") else ""
        when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if cmd == "/stop":
            account.stopped, account.stop_reason = True, f"/stop at {when}"
            reply = "🛑 Kill switch ON. No orders will be placed until you send /start."
        elif cmd == "/start":
            was = account.stopped
            account.stopped, account.stop_reason = False, ""
            reply = "▶️ Trading resumed." if was else "Already running."
            if account.risk.state.halted:
                reply += " Note: a risk halt is still active (clear it with `reset --halt-only`)."
        elif cmd == "/status":
            b = account.broker
            held = ", ".join(f"{s} (cost ${p.cost:,.2f})" for s, p in b.positions.items()) or "none"
            reply = (f"Level: {account.level} · kill switch {'ON' if account.stopped else 'off'}"
                     f"{' · RISK HALT' if account.risk.state.halted else ''}\n"
                     f"Cash ${b.cash:,.2f} · holdings: {held}\nLast run: {account.last_run or 'never'}")
        else:
            reply = HELP
        account.save()
        tg.send_message(reply)
        log.append(f"telegram {cmd or '(text)'} -> {reply.splitlines()[0]}")
    account.save()
    return log
