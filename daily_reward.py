import fcntl
import json
import os
import random
import sys
import time
from datetime import datetime, timezone

import requests

API_URL = "https://api.hellcase.com/open/newbie"
CLAIM_URL = "https://api.hellcase.com/user_level/claim_free_case/newbie"
STATE_URL = "https://api.hellcase.com/open/newbie/state"
COOLDOWN = 24 * 3600 + 60
MAX_PER_RUN = 2
DELAY_BETWEEN_ACCOUNTS = 300
CONFIG_PATH = os.path.expanduser("~/.config/hellcase-automation/config.json")
STATE_PATH = os.path.expanduser("~/.local/state/hellcase-automation/state.json")
HISTORY_PATH = os.path.expanduser("~/.local/state/hellcase-automation/history.json")
LOCK_PATH = os.path.expanduser("~/.local/state/hellcase-automation/daily-reward.lock")


def load_json(path, default):
    try:
        with open(path, "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        try:
            dfd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
        except OSError:
            pass
        else:
            try:
                os.fsync(dfd)
            except OSError:
                pass
            try:
                os.close(dfd)
            except OSError:
                pass
    except Exception:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def set_account_cookies(session, account):
    # The API sends guest session cookies on every GET; keep the account's own cookies.
    session.cookies.clear()
    session.cookies.update({
        "XSRF-TOKEN": account["xsrf"],
        "hellcase_session": account["session"],
    })


def parse_json(response):
    try:
        return response.json()
    except ValueError as exc:
        where = f" → {response.url}" if response.history else ""
        content_type = response.headers.get("content-type", "inconnu")
        raise ValueError(
            f"JSON invalide (HTTP {response.status_code} {content_type}{where})"
        ) from exc


def get_json(session, account, url):
    # Read-only GETs are retried once: network-online.target does not guarantee DNS here.
    for attempt in range(2):
        try:
            set_account_cookies(session, account)
            return parse_json(session.get(url, timeout=30))
        except (requests.RequestException, ValueError):
            if attempt:
                raise


def utc_day(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d")


def log(message):
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{stamp}] {message}", flush=True)


def load_state():
    try:
        data = load_json(STATE_PATH, {})
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def load_history():
    try:
        data = load_json(HISTORY_PATH, [])
    except ValueError:
        if os.path.getsize(HISTORY_PATH) == 0:
            return []
        raise
    return data if isinstance(data, list) else []


def extract_drop(data):
    weapons = data.get("weapons") or []
    if not weapons:
        return None
    item = weapons[0]
    if not isinstance(item, dict):
        return None
    price = item.get("steam_price_en")
    if price is None:
        price = item.get("item_price")
    return {
        "weapon": item.get("item_name"),
        "skin": item.get("skin_name"),
        "price": price,
        "rarity": item.get("rarity"),
        "exterior": item.get("steam_exterior"),
        "open_id": item.get("id"),
    }


def notify(webhook, message):
    if not webhook:
        return
    try:
        requests.post(webhook, json={"content": message}, timeout=10)
    except requests.RequestException:
        pass


def alert(webhook, state, key, day, message):
    log(message)
    record = state.get(key)
    if not isinstance(record, dict):
        record = state[key] = {}
    if record.get("last_error_day") == day:
        return
    record["last_error_day"] = day
    notify(webhook, message)


def account_is_due(account, record, now, day):
    if not isinstance(account, dict):
        return True
    if not isinstance(record, dict):
        record = {}
    last = record.get("last_claim")
    if isinstance(last, (int, float)) and now - last < COOLDOWN:
        return False
    if record.get("last_attempt_day") == day:
        return False
    return True


def due_accounts(accounts, state, now):
    day = utc_day(now)
    picked = []
    for index, account in enumerate(accounts, 1):
        key = str(index)
        record = state.get(key)
        if not isinstance(record, dict):
            record = state[key] = {}
        if account_is_due(account, record, now, day):
            picked.append((index, account, key))
    random.shuffle(picked)
    return picked[:MAX_PER_RUN]


def count_due_accounts(accounts, state, now):
    day = utc_day(now)
    return sum(1 for index, account in enumerate(accounts, 1)
               if account_is_due(account, state.get(str(index)), now, day))


def format_status(config, state, history, config_mtime, now=None):
    if now is None:
        now = time.time()
    accounts = config.get("accounts") if isinstance(config, dict) else []
    if not isinstance(accounts, list):
        accounts = []
    if not isinstance(state, dict):
        state = {}
    if not isinstance(history, list):
        history = []
    lines = []
    for index, account in enumerate(accounts, 1):
        label = account.get("username") if isinstance(account, dict) else ""
        label = label or f"compte #{index}"
        record = state.get(str(index))
        if not isinstance(record, dict):
            record = {}
        lines.append(f"compte #{index} ({label})")
        drop = None
        for entry in reversed(history):
            if not isinstance(entry, dict):
                continue
            if entry.get("account_index") == index or entry.get("account") == label:
                drop = entry
                break
        if drop:
            lines.append(f"  dernier gain: {drop.get('date') or 'jamais'} "
                         f"({drop.get('weapon') or 'inconnu'} — {drop.get('price') or 0} $)")
        else:
            lines.append("  dernier gain: jamais")
        lines.append(f"  dernière tentative: {record.get('last_attempt_day') or 'jamais'}")
        lines.append(f"  dernière erreur: {record.get('last_error_day') or 'jamais'}")
        last = record.get("last_claim")
        if isinstance(last, (int, float)) and now - last < COOLDOWN:
            remaining = int(COOLDOWN - (now - last))
            lines.append(f"  cooldown restant: ~{remaining // 3600}h{(remaining % 3600) // 60:02d}")
        elif record.get("last_attempt_day") == utc_day(now):
            lines.append("  cooldown restant: tenté aujourd'hui (UTC), pas de relance automatique")
        else:
            lines.append("  cooldown restant: prêt")
    if config_mtime is None:
        stamp = "inconnu"
    else:
        stamp = datetime.fromtimestamp(config_mtime).strftime("%Y-%m-%d %H:%M:%S")
    lines.append(f"cookies saisis le: {stamp} (mtime config, pas une preuve de validité)")
    lines.append(
        f"comptes: {len(accounts)}, "
        f"dus maintenant (estimation): {count_due_accounts(accounts, state, now)}"
    )
    return "\n".join(lines)


def print_status():
    try:
        config = load_json(CONFIG_PATH, None)
    except ValueError:
        raise SystemExit("config.json invalide")
    if not isinstance(config, dict):
        raise SystemExit("config.json introuvable ou invalide")
    state = load_state()
    try:
        history = load_history()
    except ValueError:
        history = []
    try:
        config_mtime = os.path.getmtime(CONFIG_PATH)
    except OSError:
        config_mtime = None
    print(format_status(config, state, history, config_mtime))


def main():
    try:
        config = load_json(CONFIG_PATH, None)
    except ValueError:
        raise SystemExit("config.json invalide")
    if not isinstance(config, dict):
        raise SystemExit("config.json introuvable ou invalide")
    webhook = config.get("discord_webhook_url")
    accounts = config.get("accounts")
    if not isinstance(accounts, list) or not accounts:
        raise SystemExit("config.json: 'accounts' doit contenir au moins un compte")
    history_corrupt = False
    try:
        history = load_history()
    except ValueError:
        history = []
        history_corrupt = True
    state = load_state()
    now = time.time()
    day = utc_day(now)
    first = True
    if history_corrupt:
        backup = HISTORY_PATH + ".corrupt"
        if os.path.exists(backup):
            message = "historique corrompu — backup déjà présent, historique courant ignoré/réinitialisé"
        else:
            try:
                os.replace(HISTORY_PATH, backup)
                message = "historique corrompu — ancien fichier renommé en history.json.corrupt"
            except OSError:
                message = "historique corrompu — renommage impossible, fichier laissé en place"
                log(message)
        alert(webhook, state, "_history", day, message)
        try:
            save_json(STATE_PATH, state)
        except OSError:
            log("historique corrompu — marqueur de dédup non écrit")
    due = due_accounts(accounts, state, now)
    log(f"exécution — {len(due)} compte(s) à traiter" if due else "exécution — aucun compte à traiter")

    for index, account, key in due:
        if not first:
            time.sleep(DELAY_BETWEEN_ACCOUNTS)
        first = False
        day = utc_day(time.time())
        label = f"compte #{index}"
        open_id = None
        step = "compte"
        try:
            label = account.get("username") or label
            session = requests.session()
            log(f"{label}: GET /open/newbie")
            step = "GET /open/newbie"
            info = get_json(session, account, API_URL)
            if not isinstance(info, dict):
                state[key]["last_attempt_day"] = day
                alert(webhook, state, key, day,
                      f"{label}: réponse inattendue sur GET /open/newbie — vérifier la config du compte")
                continue
            user = info.get("user")
            if not isinstance(user, dict) or not user.get("nickname"):
                state[key]["last_attempt_day"] = day
                alert(webhook, state, key, day,
                      f"{label}: session non reconnue par l'API — rafraîchir XSRF-TOKEN et hellcase_session dans config.json")
                continue
            label = account.get("username") or user.get("nickname") or label
            state[key]["last_attempt_day"] = day
            set_account_cookies(session, account)
            log(f"{label}: POST claim")
            step = "POST claim"
            claim = parse_json(session.post(CLAIM_URL, timeout=30,
                                            headers={"X-CSRF-Token": account["xsrf"]}))
            if claim.get("status") != "success" or not claim.get("open_id"):
                reason = claim.get("error_message") or "raison inconnue"
                if reason == "user_level.reward.already_claim":
                    # Covers a claim made in the browser: no second POST for 24h.
                    state[key]["last_claim"] = time.time()
                else:
                    alert(webhook, state, key, day, f"{label}: ouverture échouée — {reason}")
                continue
            state[key]["last_claim"] = time.time()
            open_id = claim.get("open_id")
            log(f"{label}: ouverture OK (open_id {open_id})")
            log(f"{label}: GET /open/newbie/state")
            step = "GET /open/newbie/state"
            state_reply = get_json(session, account, STATE_URL)
            drop = extract_drop(state_reply) if state_reply.get("status") == "success" and state_reply.get("bought") else None

            if not drop or not drop["weapon"]:
                alert(webhook, state, key, day, f"{label}: gain non renseigné par l'API (open_id {open_id})")
                continue

            history.append({
                "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "account_index": index,
                "account": label,
                "user_id": state_reply.get("user_id"),
                "case": info.get("casename"),
                "weapon": drop["weapon"],
                "skin": drop["skin"],
                "price": drop["price"],
                "rarity": drop["rarity"],
                "exterior": drop["exterior"],
                "open_id": drop["open_id"],
            })
            try:
                save_json(HISTORY_PATH, history)
            except OSError:
                history.pop()
                alert(webhook, state, key, day,
                      f"{label}: historique non écrit — disque ou permissions (open_id {open_id})")
                continue
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            if isinstance(exc, (KeyError, TypeError, AttributeError)):
                state[key]["last_attempt_day"] = day
            detail = f" (open_id {open_id})" if open_id else ""
            # shortcut: logs show step; Discord shows exception class (not body) for LXC triage.
            err = type(exc).__name__
            if isinstance(exc, ValueError):
                err = f"{err}: {exc}"
            kind = ("réseau" if isinstance(exc, requests.RequestException)
                    and not isinstance(exc, requests.exceptions.JSONDecodeError)
                    else "réponse inattendue")
            log(f"{label}: {step} — {kind} ({err}){detail}")
            alert(webhook, state, key, day,
                  f"{label}: appel échoué — {kind} sur {step} ({err}){detail}")
            continue
        finally:
            try:
                save_json(STATE_PATH, state)
            except OSError:
                detail = f" (open_id {open_id})" if open_id else ""
                message = f"{label}: état local non écrit — disque ou permissions{detail}"
                log(message)
                notify(webhook, message)

        message = f"{label}: {drop['weapon']} — {drop['price']} $"
        if drop["skin"]:
            message += f" ({drop['skin']}, {drop['rarity']}, {drop['exterior']})"
        log(message)
        notify(webhook, message)


def run_locked():
    try:
        with open(LOCK_PATH, "a") as lock:
            try:
                os.chmod(LOCK_PATH, 0o600)
            except OSError:
                pass
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main()
    except BlockingIOError:
        pass


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--status"]:
        print_status()
    elif args:
        raise SystemExit("usage: python3 daily_reward.py [--status]")
    else:
        run_locked()
