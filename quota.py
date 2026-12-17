#!/usr/bin/env python3
"""Quota Checker — pencatat kuota lokal, tanpa login dan tanpa kredensial.

Kenapa manual? Kuota langganan konsumen (mis. Gemini AI Plus, Muse)
tidak dibuka lewat API publik, jadi alat apa pun yang mengaku bisa
membacanya otomatis pasti memakai login/scraping akunmu. Alat ini
memilih jalur jujur: kamu catat pemakaian atau sisa persen yang kamu
lihat di aplikasi resmi, alat ini yang menghitung sisanya, kapan
jendela bergeser, dan kapan kuota kira-kira habis kalau ritmemu
seperti sekarang.

Semua data tinggal di komputermu: satu file config JSON dan satu
file catatan JSONL. Tidak ada jaringan, tidak ada akun, tidak ada
token.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_CONFIG = Path("quota-config.json")
DEFAULT_LOG = Path("quota-log.jsonl")

# Preset siap pakai. Semuanya generik: nama, limit 100, dan jendelanya
# hanya pola yang umum dipakai kuota AI, BUKAN kuota resmi layanan mana
# pun. Ganti nama/label/limit-nya sesuai paketmu sendiri.
PRESET_5_JAM = {
    "label": "Layanan jendela 5 jam",
    "limit": 100,
    "unit": "persen-jendela",
    "window_hours": 5,
    "warn_at_percent": 80,
    "snapshot_stale_after_hours": 2,
}
PRESET_7_HARI = {
    "label": "Layanan jendela 7 hari",
    "limit": 100,
    "unit": "persen-mingguan",
    "window_hours": 168,
    "warn_at_percent": 80,
    "snapshot_stale_after_hours": 24,
}
PRESETS = {
    "jendela-5-jam": {"services": {"layanan-5-jam": dict(PRESET_5_JAM)}},
    "jendela-7-hari": {"services": {"layanan-7-hari": dict(PRESET_7_HARI)}},
    "gabungan": {
        "services": {
            "layanan-5-jam": dict(PRESET_5_JAM),
            "layanan-7-hari": dict(PRESET_7_HARI),
        }
    },
}
EXAMPLE_CONFIG = PRESETS["gabungan"]


def parse_time(value: str) -> datetime:
    """Parse ISO-8601; tanpa zona waktu dianggap waktu lokal."""
    text = value.strip().replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.astimezone()
    return moment


def now_local() -> datetime:
    return datetime.now().astimezone()


def load_config(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(
            f"Config belum ada: {path}\n"
            f"Jalankan dulu: python3 quota.py init --config {path}"
        )
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Config tidak valid JSON: {path} ({exc})") from exc
    services = config.get("services")
    if not isinstance(services, dict) or not services:
        raise SystemExit("Config harus punya objek 'services' yang tidak kosong.")
    for name, svc in services.items():
        for field in ("limit", "window_hours"):
            if not isinstance(svc.get(field), (int, float)) or svc[field] <= 0:
                raise SystemExit(f"Layanan '{name}': '{field}' harus angka > 0.")
        stale = svc.get("snapshot_stale_after_hours")
        if stale is not None and (not isinstance(stale, (int, float)) or stale <= 0):
            raise SystemExit(
                f"Layanan '{name}': 'snapshot_stale_after_hours' harus angka > 0."
            )
    return config


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
            row["_time"] = parse_time(row["at"])
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            raise SystemExit(f"Catatan rusak di {path} baris {lineno}: {exc}") from exc
        rows.append(row)
    rows.sort(key=lambda r: r["_time"])
    return rows


def append_log(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


@dataclass
class Status:
    service: str
    label: str
    unit: str
    limit: float
    used: float
    remaining: float
    used_percent: float
    window_hours: float
    window_start: datetime
    next_relief_at: datetime | None  # kapan catatan tertua keluar jendela
    relief_amount: float
    burn_per_hour: float | None
    eta_empty_at: datetime | None
    basis: str  # "catatan" atau "snapshot+catatan"
    warn_at_percent: float
    last_snapshot_at: datetime | None
    snapshot_age_hours: float | None
    snapshot_stale_after_hours: float
    snapshot_stale: bool

    @property
    def level(self) -> str:
        if self.remaining <= 0:
            return "habis"
        if self.used_percent >= self.warn_at_percent:
            return "waspada"
        return "aman"

    def to_dict(self) -> dict:
        return {
            "service": self.service,
            "label": self.label,
            "unit": self.unit,
            "limit": self.limit,
            "used": round(self.used, 4),
            "remaining": round(self.remaining, 4),
            "used_percent": round(self.used_percent, 2),
            "window_hours": self.window_hours,
            "window_start": self.window_start.isoformat(),
            "next_relief_at": self.next_relief_at.isoformat() if self.next_relief_at else None,
            "relief_amount": round(self.relief_amount, 4),
            "burn_per_hour": round(self.burn_per_hour, 4) if self.burn_per_hour else None,
            "eta_empty_at": self.eta_empty_at.isoformat() if self.eta_empty_at else None,
            "basis": self.basis,
            "level": self.level,
            "last_snapshot_at": (
                self.last_snapshot_at.isoformat() if self.last_snapshot_at else None
            ),
            "snapshot_age_hours": (
                round(self.snapshot_age_hours, 2)
                if self.snapshot_age_hours is not None
                else None
            ),
            "snapshot_stale_after_hours": self.snapshot_stale_after_hours,
            "snapshot_stale": self.snapshot_stale,
        }


def compute_status(config: dict, rows: list[dict], service: str, moment: datetime) -> Status:
    services = config["services"]
    if service not in services:
        known = ", ".join(sorted(services))
        raise SystemExit(f"Layanan '{service}' tidak ada di config. Yang ada: {known}")
    svc = services[service]
    limit = float(svc["limit"])
    window = timedelta(hours=float(svc["window_hours"]))
    window_start = moment - window

    mine = [r for r in rows if r.get("service") == service and r["_time"] <= moment]
    in_window = [r for r in mine if r["_time"] > window_start]

    snapshots = [r for r in in_window if r.get("type") == "snapshot"]
    events = [r for r in in_window if r.get("type", "use") == "use"]

    basis = "catatan"
    if snapshots:
        snap = snapshots[-1]
        # Snapshot = sisa persen yang kamu lihat di aplikasi resmi.
        # Pemakaian sebelum snapshot dianggap sudah termasuk di dalamnya.
        used = limit * (1 - float(snap["remaining_percent"]) / 100.0)
        events = [e for e in events if e["_time"] > snap["_time"]]
        basis = "snapshot+catatan"
    else:
        used = 0.0
    used += sum(float(e["amount"]) for e in events)
    used = max(0.0, min(used, limit)) if basis == "snapshot+catatan" else max(0.0, used)
    remaining = max(0.0, limit - used)

    # Kapan ruang pertama bebas lagi: catatan tertua di jendela keluar.
    next_relief_at = None
    relief_amount = 0.0
    counted = events if basis == "snapshot+catatan" else in_window
    if counted:
        oldest = counted[0]
        next_relief_at = oldest["_time"] + window
        relief_amount = float(oldest.get("amount", 0) or 0)

    # Laju bakar dari catatan pemakaian di jendela (bukan dari snapshot).
    burn = None
    eta = None
    use_events = events  # hanya yang benar-benar terhitung di atas
    if len(use_events) >= 2 and remaining > 0:
        span_hours = (use_events[-1]["_time"] - use_events[0]["_time"]).total_seconds() / 3600
        total = sum(float(e["amount"]) for e in use_events)
        if span_hours > 0 and total > 0:
            burn = total / span_hours
            eta = moment + timedelta(hours=remaining / burn)

    # Pengingat snapshot: angka resmi terakhir yang kamu catat makin
    # tua makin tidak bisa dipercaya, karena pemakaian di luar catatan
    # (mis. dari HP) tidak ikut terhitung. Ambang basi bisa diatur per
    # layanan; default-nya setengah jendela, maksimal 24 jam.
    all_snapshots = [r for r in mine if r.get("type") == "snapshot"]
    last_snapshot_at = all_snapshots[-1]["_time"] if all_snapshots else None
    snapshot_age_hours = (
        (moment - last_snapshot_at).total_seconds() / 3600
        if last_snapshot_at
        else None
    )
    stale_after = float(
        svc.get(
            "snapshot_stale_after_hours",
            min(24.0, float(svc["window_hours"]) / 2),
        )
    )
    snapshot_stale = snapshot_age_hours is None or snapshot_age_hours > stale_after

    return Status(
        service=service,
        label=svc.get("label", service),
        unit=svc.get("unit", "unit"),
        limit=limit,
        used=used,
        remaining=remaining,
        used_percent=(used / limit * 100.0) if limit else 0.0,
        window_hours=float(svc["window_hours"]),
        window_start=window_start,
        next_relief_at=next_relief_at,
        relief_amount=relief_amount,
        burn_per_hour=burn,
        eta_empty_at=eta,
        basis=basis,
        warn_at_percent=float(svc.get("warn_at_percent", 80)),
        last_snapshot_at=last_snapshot_at,
        snapshot_age_hours=snapshot_age_hours,
        snapshot_stale_after_hours=stale_after,
        snapshot_stale=snapshot_stale,
    )


def fmt_num(value: float) -> str:
    return f"{value:g}"


def fmt_when(moment: datetime | None, ref: datetime) -> str:
    if moment is None:
        return "-"
    delta = moment - ref
    hours = delta.total_seconds() / 3600
    if hours < 0:
        return moment.strftime("%d %b %H:%M")
    if hours < 1:
        return f"{moment.strftime('%H:%M')} ({int(delta.total_seconds() // 60)} mnt lagi)"
    if hours < 48:
        return f"{moment.strftime('%d %b %H:%M')} ({hours:.1f} jam lagi)"
    return f"{moment.strftime('%d %b %H:%M')} ({hours / 24:.1f} hari lagi)"


def snapshot_reminder(st: Status) -> str | None:
    """Pengingat bila angka resmi terakhir sudah basi (atau belum ada)."""
    if not st.snapshot_stale:
        return None
    if st.last_snapshot_at is None:
        return (
            f"pengingat: {st.service} belum pernah snapshot. Lihat sisa persen "
            f"di aplikasi resmi lalu catat: "
            f"python3 quota.py snapshot {st.service} --remaining-percent <sisa>"
        )
    age = st.snapshot_age_hours or 0.0
    umur = f"{age:.1f} jam" if age < 48 else f"{age / 24:.1f} hari"
    return (
        f"pengingat: snapshot {st.service} terakhir {umur} lalu "
        f"(ambang basi {fmt_num(st.snapshot_stale_after_hours)} jam). "
        f"Angkanya mungkin sudah tidak akurat — catat snapshot baru dari "
        f"aplikasi resmi sebelum mengambil keputusan sesi."
    )


def print_status(st: Status, moment: datetime) -> None:
    bar_len = 24
    filled = int(round(bar_len * min(st.used_percent, 100) / 100))
    bar = "#" * filled + "-" * (bar_len - filled)
    print(f"{st.label}  [{bar}] {st.used_percent:.0f}% terpakai  ({st.level})")
    print(f"  sisa      : {fmt_num(st.remaining)} dari {fmt_num(st.limit)} {st.unit}")
    print(f"  jendela   : {fmt_num(st.window_hours)} jam bergeser (rolling)")
    print(f"  dasar     : {st.basis}")
    if st.next_relief_at:
        print(
            f"  ruang bebas berikutnya: {fmt_when(st.next_relief_at, moment)}"
            + (f" (+{fmt_num(st.relief_amount)} {st.unit})" if st.relief_amount else "")
        )
    if st.burn_per_hour:
        print(f"  laju bakar: {st.burn_per_hour:.2f} {st.unit}/jam")
        print(f"  perkiraan habis: {fmt_when(st.eta_empty_at, moment)}")
    reminder = snapshot_reminder(st)
    if reminder:
        print(f"  {reminder}")


def cmd_presets(args) -> int:
    print("Preset siap pakai (generik, bukan kuota resmi layanan mana pun):")
    for name, preset in PRESETS.items():
        layanan = ", ".join(
            f"{svc} (jendela {fmt_num(cfg['window_hours'])} jam, "
            f"snapshot basi setelah {fmt_num(cfg['snapshot_stale_after_hours'])} jam)"
            for svc, cfg in preset["services"].items()
        )
        print(f"  {name}: {layanan}")
    print("Pakai: python3 quota.py init --preset <nama>")
    return 0


def cmd_init(args) -> int:
    path = Path(args.config)
    if path.exists() and not args.force:
        print(f"Config sudah ada, tidak ditimpa: {path} (pakai --force untuk menimpa)")
        return 1
    preset = PRESETS[args.preset]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(preset, indent=2) + "\n", encoding="utf-8")
    print(f"Config preset '{args.preset}' ditulis ke {path}.")
    print("Ubah nama, label, dan limit-nya sesuai paketmu.")
    print("Preset ini generik dan bukan kuota resmi siapa pun.")
    return 0


def cmd_add(args) -> int:
    config = load_config(Path(args.config))
    if args.service not in config["services"]:
        raise SystemExit(f"Layanan '{args.service}' tidak ada di config.")
    if args.amount <= 0:
        raise SystemExit("Jumlah pemakaian harus > 0.")
    at = parse_time(args.at) if args.at else now_local()
    append_log(Path(args.log), {
        "type": "use",
        "service": args.service,
        "amount": args.amount,
        "at": at.isoformat(),
        "note": args.note or "",
    })
    print(f"Tercatat: {args.service} +{fmt_num(args.amount)} pada {at.strftime('%d %b %H:%M')}")
    return 0


def cmd_snapshot(args) -> int:
    config = load_config(Path(args.config))
    if args.service not in config["services"]:
        raise SystemExit(f"Layanan '{args.service}' tidak ada di config.")
    if not 0 <= args.remaining_percent <= 100:
        raise SystemExit("--remaining-percent harus antara 0 dan 100.")
    at = parse_time(args.at) if args.at else now_local()
    append_log(Path(args.log), {
        "type": "snapshot",
        "service": args.service,
        "remaining_percent": args.remaining_percent,
        "at": at.isoformat(),
        "note": args.note or "",
    })
    print(
        f"Snapshot tercatat: {args.service} sisa {fmt_num(args.remaining_percent)}% "
        f"pada {at.strftime('%d %b %H:%M')}"
    )
    return 0


def cmd_status(args) -> int:
    config = load_config(Path(args.config))
    rows = read_log(Path(args.log))
    moment = parse_time(args.now) if args.now else now_local()
    names = [args.service] if args.service else sorted(config["services"])
    statuses = [compute_status(config, rows, name, moment) for name in names]
    if args.json:
        print(json.dumps([s.to_dict() for s in statuses], indent=2, ensure_ascii=False))
    else:
        for i, st in enumerate(statuses):
            if i:
                print()
            print_status(st, moment)
    return 0


def cmd_plan(args) -> int:
    """Berapa sesi lagi yang muat dengan sisa kuota sekarang."""
    if args.cost_per_session <= 0:
        raise SystemExit("--cost-per-session harus > 0.")
    config = load_config(Path(args.config))
    rows = read_log(Path(args.log))
    moment = parse_time(args.now) if args.now else now_local()
    st = compute_status(config, rows, args.service, moment)
    fits = int(st.remaining // args.cost_per_session)
    print(f"{st.label}: sisa {fmt_num(st.remaining)} {st.unit}.")
    print(
        f"Dengan biaya {fmt_num(args.cost_per_session)} {st.unit}/sesi, "
        f"muat {fits} sesi lagi di jendela ini."
    )
    if fits == 0 and st.next_relief_at:
        print(f"Ruang berikutnya bebas {fmt_when(st.next_relief_at, moment)}.")
    reminder = snapshot_reminder(st)
    if reminder:
        print(reminder)
    return 0


def cmd_check(args) -> int:
    """Untuk skrip/cron: exit 0 aman, 2 waspada, 3 habis.

    Dengan --require-fresh-snapshot, snapshot yang basi (atau belum
    pernah ada) menaikkan exit code jadi 4 — enak untuk pengingat
    berkala: cron menjalankan check, dan kamu diingatkan mencatat
    snapshot baru hanya saat angkanya memang sudah basi.
    """
    config = load_config(Path(args.config))
    rows = read_log(Path(args.log))
    moment = parse_time(args.now) if args.now else now_local()
    names = [args.service] if args.service else sorted(config["services"])
    worst = 0
    for name in names:
        st = compute_status(config, rows, name, moment)
        print(f"{st.service}: {st.level} ({st.used_percent:.0f}% terpakai)")
        reminder = snapshot_reminder(st)
        if reminder:
            print(f"  {reminder}")
            if args.require_fresh_snapshot:
                worst = max(worst, 4)
        worst = max(worst, {"aman": 0, "waspada": 2, "habis": 3}[st.level])
    return worst


def cmd_import_csv(args) -> int:
    """Impor catatan lama dari CSV: kolom at,service,amount,note."""
    config = load_config(Path(args.config))
    count = 0
    with open(args.csv, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            service = (row.get("service") or "").strip()
            if service not in config["services"]:
                raise SystemExit(f"Baris CSV layanan tidak dikenal: {service!r}")
            at = parse_time(row["at"])
            append_log(Path(args.log), {
                "type": "use",
                "service": service,
                "amount": float(row["amount"]),
                "at": at.isoformat(),
                "note": (row.get("note") or "").strip(),
            })
            count += 1
    print(f"{count} catatan diimpor ke {args.log}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="quota.py",
        description="Pencatat kuota lokal tanpa login. Lihat README untuk konsepnya.",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--log", default=str(DEFAULT_LOG))
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("presets", help="lihat preset layanan siap pakai")
    p.set_defaults(func=cmd_presets)

    p = sub.add_parser("init", help="tulis config dari preset")
    p.add_argument(
        "--preset",
        choices=sorted(PRESETS),
        default="gabungan",
        help="preset generik: jendela-5-jam, jendela-7-hari, atau gabungan",
    )
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add", help="catat satu pemakaian")
    p.add_argument("service")
    p.add_argument("amount", type=float)
    p.add_argument("--at", help="waktu ISO-8601, default sekarang")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("snapshot", help="catat sisa persen dari aplikasi resmi")
    p.add_argument("service")
    p.add_argument("--remaining-percent", type=float, required=True)
    p.add_argument("--at")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("status", help="lihat sisa kuota")
    p.add_argument("service", nargs="?")
    p.add_argument("--now", help="anggap sekarang waktu ini (untuk uji)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("plan", help="berapa sesi lagi yang muat")
    p.add_argument("service")
    p.add_argument("--cost-per-session", type=float, required=True)
    p.add_argument("--now")
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser(
        "check",
        help="exit code untuk skrip: 0 aman, 2 waspada, 3 habis, "
        "4 snapshot basi (dengan --require-fresh-snapshot)",
    )
    p.add_argument("service", nargs="?")
    p.add_argument("--now")
    p.add_argument(
        "--require-fresh-snapshot",
        action="store_true",
        help="exit 4 bila snapshot terakhir sudah basi atau belum ada",
    )
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("import-csv", help="impor CSV: at,service,amount,note")
    p.add_argument("csv")
    p.set_defaults(func=cmd_import_csv)

    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
