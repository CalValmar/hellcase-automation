# Hellcase Automation Resilience Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Détecter les sessions Hellcase non reconnues avant le POST de claim, rendre les messages d’erreur actionnables, durcir les écritures de state/history, ajouter un `--status` read-only et documenter la règle d’ordre stable des comptes.

**Architecture:** Un seul script Python stdlib + `requests`, avec des tests offline utilisant un faux API. Les garde-fous sont placés dans `main()` juste après le `GET /open/newbie` déjà existant. `--status` est une branche early dans `__main__`, avant tout lock, fichier d’état modifié ou appel réseau. Aucun nouvel endpoint, service, timer, daemon ou dépendance.

**Tech Stack:** Python 3.6+ (f-strings), `requests`, `unittest`, systemd existant, `setup.sh` (bash).

**Spec:** `docs/superpowers/plans/2026-12-17-hellcase-automation-resilience.md` — section « Arbitrage / design » ci-dessous.

## Global Constraints

- Vérifier depuis la racine du dépôt avec `python3 -m unittest discover -s tests -t . -v` ; les tests n’appellent jamais Hellcase.
- Ne jamais exécuter `daily_reward.py`, démarrer le service ni le timer comme test : un compte dû ouvrirait une vraie caisse.
- Ne jamais envoyer de POST `claim` avec de vrais cookies depuis un test ou `curl`. `GET /open/newbie` est le seul appel read-only sûr.
- Ne jamais logger de réponse brute ; uniquement statut HTTP, content-type et URL finale.
- `state.json` est indexé par position : l’ordre du tableau `accounts` doit rester stable. Ne pas changer le format de `state.json`.
- Une alerte par compte et par jour UTC (`last_error_day`) ; `last_attempt_day` empêche la relance le même jour.
- Ne pas casser : lock `fcntl`, absence de `Restart=`, aucun retry du POST claim, `last_attempt_day` posé avant le POST, `already_claim` silencieux avec `last_claim`, history écrit avant state, fichiers 600 / dossiers 700, secrets hors du dépôt.
- PONYTAIL full : plus petit changement complet, pas de nouvelle dépendance pour quelques lignes, pas d’abstraction spéculative, pas de GUI ni de listener réseau.

## Review Focus

- `GET /open/newbie` répond 200 JSON sans `user.nickname` → aucun POST claim, `last_attempt_day` posé, alerte actionnable une fois/jour, aucun `last_claim` ni history. Test : T1.
- `GET /open/newbie` répond avec un payload non-dict → aucun POST claim, `last_attempt_day` posé, pas de replay horaire bruyant. Test : T1.
- Écriture de `state.json`/`history.json` interrompue par un crash → fichier fsyncé, dossier fsyncé en best-effort, `.tmp` nettoyé. Test : T2.
- `weapons[0]` n’est pas un dict → message « gain non renseigné par l’API (open_id …) », pas une erreur générique, pas de crash. Test : T3.
- Sortie de `--status` → aucun `xsrf`, `session`, webhook ni contenu de `.captures/`. Test : T4.
- Insertion d’un compte au milieu de `accounts` → risque documenté ; aucun garde logique (faux sentiment de sécurité). Test : lecture T5.

---

## Arbitrage / design

| Proposition | Décision | Raison |
|---|---|---|
| Guard avant POST si `info` / `user` / `nickname` invalide | **Garder** | Point de contrôle déterministe : le GET est déjà fait, on peut poser `last_attempt_day`, alerter clairement et `continue` sans POST, `open_id` ni `last_claim`. |
| Indice factuel sur 403 HTML après redirect | **Rejeter comme correctif principal** | Trop tardif et ambigu (WAF/maintenance possibles). Les détails HTTP déjà loggés suffisent ; ne jamais dire « token expiré ». |
| Traiter `info` non-dict explicitement | **Garder** | Corrige le replay horaire. Branche explicite, sans élargir l’`except` générique. |
| `save_json()` : flush + fsync fichier/dossier, cleanup tmp | **Garder** | Petit durcissement d’intégrité, best-effort, sans changement de format. |
| Message « backup déjà présent » honnête | **Garder** | Corrige une affirmation fausse, aucun changement de comportement. |
| `extract_drop()` refuse `weapons[0]` non-dict | **Garder** | Réutilise le chemin déjà prévu « gain non renseigné » avec `open_id`. |
| Lock `0600` + cleanup tmp | **Garder** | Hygiène locale minime, best-effort. |
| `setup.sh --system` chown ciblé des restes connus | **Garder, étroit** | Uniquement `daily-reward.lock`, `history.json.corrupt`, `*.json.tmp` sous `STATE_DIR`. |
| `--status` CLI read-only | **Garder, minimal** | Early branch avant lock/réseau ; aucun secret affiché. |
| Note README sur l’ordre stable | **Garder** | Coût nul, prévient la vraie erreur opérateur. |
| Garde « clés numériques hors `1..len(accounts)` » | **Rejeter** | Ne détecte pas une insertion à taille constante ; faux sentiment de sécurité. |
| Ajustement timing maintenant | **Rejeter** | Valeurs actuelles sûres jusqu’à ~4 comptes ; à recoupler plus tard si croissance observée. |

---

### Task 1: Sessions non reconnues et payload GET invalide

**Files:**
- Modify: `daily_reward.py:201-205`
- Test: `tests/test_daily_reward.py`

**Interfaces:**
- Consumes: `get_json(session, account, API_URL)`, `alert(webhook, state, key, day, message)`, `state[key]`, `label`, `day`.
- Produces: nouveaux chemins de `continue` avant le POST ; aucun `open_id`, aucun `last_claim`.

- [ ] **Step 1: Write the failing tests**

```python
def test_missing_user_nickname_skips_claim_and_alerts_once_per_day(self):
    # GET 200 JSON with user dict but no nickname.
    # Assert: no claim POST, one Discord post containing
    # "session non reconnue par l'API" and "rafraîchir XSRF-TOKEN et hellcase_session",
    # state["1"]["last_attempt_day"] == today, no "last_claim", a second main()
    # the same day posts no new webhook.

def test_missing_user_object_skips_claim(self):
    # GET payload {"status": "success", "user": "oops"}.
    # Assert: no claim POST, alert "session non reconnue par l'API",
    # last_attempt_day set.

def test_non_dict_case_info_skips_claim_and_marks_attempt(self):
    # GET payload is a list.
    # Assert: no claim POST, alert contains "réponse inattendue sur GET /open/newbie",
    # last_attempt_day set so the next hourly run does not pick it.
```

Adapter `test_broken_api_user_shape_is_not_retried_the_same_day` : conserver `post_calls.count(CLAIM_URL) == 0` et `last_attempt_day`, remplacer l’assertion sur `"appel échoué"` par `"session non reconnue par l'API"`.

- [ ] **Step 2: Run the targeted tests to see them fail**

Run: `python3 -m unittest tests.test_daily_reward.DailyRewardTest.test_missing_user_nickname_skips_claim_and_alerts_once_per_day tests.test_daily_reward.DailyRewardTest.test_missing_user_object_skips_claim tests.test_daily_reward.DailyRewardTest.test_non_dict_case_info_skips_claim_and_marks_attempt tests.test_daily_reward.DailyRewardTest.test_broken_api_user_shape_is_not_retried_the_same_day -v`

Expected: FAIL

- [ ] **Step 3: Implement the guard in `main()`**

Après `info = get_json(session, account, API_URL)` :
- si `not isinstance(info, dict)` : poser `state[key]["last_attempt_day"] = day`, `alert(..., f"{label}: réponse inattendue sur GET /open/newbie — vérifier la config du compte")`, `continue`.
- sinon `user = info.get("user")` ; si `not isinstance(user, dict) or not user.get("nickname")` : poser `last_attempt_day`, `alert(..., f"{label}: session non reconnue par l'API — rafraîchir XSRF-TOKEN et hellcase_session dans config.json")`, `continue`.
- Ne pas modifier l’`except` générique ni `get_json()`. Le `finally` existant sauvegarde l’état.

- [ ] **Step 4: Run the targeted tests**

Run: same command as Step 2.

Expected: PASS

- [ ] **Step 5: Run the full suite**

Run: `python3 -m unittest discover -s tests -t . -v`

Expected: 100+ tests PASS, aucun appel réseau réel.

- [ ] **Step 6: Commit**

```bash
git add daily_reward.py tests/test_daily_reward.py
git commit -m "fix: skip claim when API session is not recognized"
```

---

### Task 2: Écritures atomiques crash-durables

**Files:**
- Modify: `daily_reward.py:30-35`
- Test: `tests/test_daily_reward.py`

**Interfaces:**
- Consumes: `save_json(path, data)`.
- Produces: même signature, mêmes erreurs remontées ; fichier cible inchangé si l’écriture échoue.

- [ ] **Step 1: Write the failing test**

```python
def test_save_json_fsyncs_file_and_cleans_tmp_on_replace_failure(self):
    # Patch os.fsync to record calls, os.replace to raise OSError.
    # Assert: fsync called for the file fd, path+".tmp" no longer exists,
    # target file unchanged.
```

Ajouter/renforcer `test_save_json_keeps_file_mode_600` : `stat.S_IMODE(os.stat(path).st_mode) == 0o600`.

- [ ] **Step 2: Run it to see it fail**

Run: `python3 -m unittest tests.test_daily_reward.DailyRewardTest.test_save_json_fsyncs_file_and_cleans_tmp_on_replace_failure -v`

Expected: FAIL

- [ ] **Step 3: Implement `save_json(path, data)`**

```python
def save_json(path, data):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        dfd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
        try:
            os.fsync(dfd)
        except OSError:
            pass
        finally:
            os.close(dfd)
    except Exception:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
```

- [ ] **Step 4: Run targeted tests then full suite**

Run: `python3 -m unittest discover -s tests -t . -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add daily_reward.py tests/test_daily_reward.py
git commit -m "fix: fsync state files atomically"
```

---

### Task 3: Petits correctifs défensifs groupés

**Files:**
- Modify: `daily_reward.py:96-111`, `daily_reward.py:173-180`, `daily_reward.py:281-288`, `setup.sh`, `tests/test_daily_reward.py`, `tests/test_deployment.py`

**Interfaces:**
- Consumes: `extract_drop(data)`, `run_locked()`, helpers de setup sandbox.
- Produces: mêmes signatures ; comportement plus tolérant.

- [ ] **Step 1: Write the failing tests**

```python
def test_non_dict_weapon_item_is_treated_as_missing_drop(self):
    # state_reply weapons=[None] or ["x"].
    # Assert: no history row, alert contains "gain non renseigné par l'API (open_id 123)",
    # no "appel échoué".

def test_corrupt_history_existing_backup_message_is_honest(self):
    # invalid history.json + existing history.json.corrupt.
    # Assert: post contains "historique courant ignoré/réinitialisé",
    # not "fichier courant conservé".

def test_lock_file_is_created_with_mode_600(self):
    # run_locked() with main mocked in a temp HOME.
    # Assert: stat.S_IMODE(os.stat(lock).st_mode) == 0o600.
```

Ajouter un cas sandbox `setup.sh --system` avec `daily-reward.lock` et `history.json.corrupt` préexistants root-owned : vérifier qu’ils sont chownés vers l’utilisateur de service sans être créés s’ils sont absents.

- [ ] **Step 2: Run targeted tests**

Run: `python3 -m unittest tests.test_daily_reward.DailyRewardTest.test_non_dict_weapon_item_is_treated_as_missing_drop tests.test_daily_reward.DailyRewardTest.test_corrupt_history_existing_backup_message_is_honest tests.test_daily_reward.DailyRewardTest.test_lock_file_is_created_with_mode_600 -v`

Expected: FAIL

- [ ] **Step 3: Implement the changes**

- `extract_drop()` : après `item = weapons[0]`, `if not isinstance(item, dict): return None`.
- Remplacer le message `"historique corrompu — backup déjà présent, fichier courant conservé"` par `"historique corrompu — backup déjà présent, historique courant ignoré/réinitialisé"`.
- `run_locked()` : après l’ouverture du lock, best-effort `os.chmod(LOCK_PATH, 0o600)` avant `flock`.
- `setup.sh` mode system : chown ciblé best-effort de `$STATE_DIR/daily-reward.lock`, `$STATE_DIR/history.json.corrupt`, `$STATE_DIR/history.json.tmp`, `$STATE_DIR/state.json.tmp` uniquement s’ils existent ; ne pas créer ces fichiers, ne pas balayer en glob large.

- [ ] **Step 4: Run full suite**

Run: `python3 -m unittest discover -s tests -t . -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add daily_reward.py setup.sh tests/test_daily_reward.py tests/test_deployment.py
git commit -m "fix: harden drop parsing and state-file hygiene"
```

---

### Task 4: Commande `--status` read-only

**Files:**
- Modify: `daily_reward.py`, `tests/test_daily_reward.py`, `README.md`

**Interfaces:**
- Produces: `format_status(config, state, history, config_mtime, now=None) -> str`, `print_status() -> None`.
- Consumes: `load_json`, `load_state`, `load_history`, `CONFIG_PATH`, `STATE_PATH`, `HISTORY_PATH`, constantes `COOLDOWN`, `MAX_PER_RUN`.

- [ ] **Step 1: Write the failing tests**

```python
def test_format_status_hides_secrets_and_shows_expected_fields(self):
    # Config with xsrf="xsrf-token", session="session-secret",
    # webhook="https://example.invalid/hook"; known state/history.
    # Assert: output contains "compte #1 (Alice)", "dernier gain",
    # "dernière erreur", "cooldown restant", "cookies saisis le";
    # assert not in output: "xsrf-token", "session-secret", "example.invalid/hook".

def test_status_does_not_call_network_or_lock(self):
    # Subprocess: python3 daily_reward.py --status with temp config/state/history,
    # requests mocked or network unavailable.
    # Assert: exit 0, no lock acquired, no API call.
```

- [ ] **Step 2: Run them to see them fail**

Run: `python3 -m unittest tests.test_daily_reward.DailyRewardTest.test_format_status_hides_secrets_and_shows_expected_fields tests.test_daily_reward.DailyRewardTest.test_status_does_not_call_network_or_lock -v`

Expected: FAIL

- [ ] **Step 3: Implement**

- Importer `sys`.
- `format_status(...)` : fonction pure, retourne les lignes suivantes par compte, sans aucun secret :
  - `compte #<n> (<label>)`
  - `  dernier gain: <YYYY-MM-DD HH:MM:SS UTC | jamais> (<weapon> — <price> $)`
  - `  dernière tentative: <YYYY-MM-DD | jamais>`
  - `  dernière erreur: <YYYY-MM-DD | jamais>`
  - `  cooldown restant: <~HhMm | prêt>`
  - ligne globale : `cookies saisis le: <YYYY-MM-DD HH:MM:SS local | inconnu> (mtime config, pas une preuve de validité)`
  - ligne globale : `comptes: <N>, dus maintenant (estimation): <M>` via une petite fonction read-only `count_due_accounts(...)` qui ne mute pas l’état réel.
- `print_status()` : charge config/state/history avec les helpers tolérants existants, lit `os.path.getmtime(CONFIG_PATH)` si disponible, imprime `format_status(...)`. Ne modifie aucun fichier, n’appelle ni `notify` ni `requests`.
- Dans `__main__` : si `sys.argv[1:] == ["--status"]`, appeler `print_status()` et sortir avant `run_locked()`. Toute autre argument : `SystemExit("usage: python3 daily_reward.py [--status]")`.

- [ ] **Step 4: Run full suite**

Run: `python3 -m unittest discover -s tests -t . -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add daily_reward.py tests/test_daily_reward.py README.md
git commit -m "feat: add read-only --status command"
```

---

### Task 5: Documenter l’ordre stable des comptes

**Files:**
- Modify: `README.md`

- [ ] **Step 1: Add the note**

Dans la section Setup/Behavior :

```markdown
Ajouter les nouveaux comptes **à la fin** du tableau `accounts`. Ne pas insérer,
supprimer ni réordonner les entrées : `state.json` est indexé par position.
Si l'ordre change, supprimer `~/.local/state/hellcase-automation/state.json`
(ou accepter des cooldowns/erreurs décalés). `already_claim` côté API limite le
risque de double ouverture.
```

- [ ] **Step 2: Review manually**

Run: `git diff -- README.md`

Expected: texte clair, aucun secret, aucune commande dangereuse.

- [ ] **Step 3: Commit**

```bash
git add README.md
git commit -m "docs: document stable account order"
```

---

## SKIP explicites

- GUI locale ou exposée, dashboard HTTP, endpoint réseau : surface de secrets inutile, `127.0.0.1` insuffisant sur LXC partagé. Discord + journal + `--status` suffisent.
- Changement de format de `state.json` ou ajout d’identifiants stables de comptes : hors contrainte (index par position), migration risquée.
- Nouveaux services, timers, daemons, parallélisation, sortie du sleep hors lock : contredit le modèle de sécurité actuel.
- Nouvelles dépendances.
- Réglage du timing maintenant (`MAX_PER_RUN`, `DELAY_BETWEEN_ACCOUNTS`, `TimeoutStartSec`) : pas de besoin prouvé ; seulement si >4 comptes, en ajustant les trois ensemble d’après des mesures réelles.
- Garde logique sur les clés numériques hors plage : ne détecte pas l’insertion à taille constante.
- Message « token expiré » ou parsing spéculatif du 403 HTML : non prouvé, potentiellement faux.
- Retry du POST claim ou modification du flux de claim : interdit.

## Risques résiduels

- Une session réellement morte mais avec `user.nickname` présent ne sera pas détectée par le guard ; elle retombera sur le chemin d’erreur existant.
- La dédup `last_error_day` peut masquer une cause différente le même jour : accepté pour éviter le spam Discord.
- Un JSON invalide sur GET après le retry unique reste retenté les heures suivantes : voulu, pour ne pas rater un endpoint rétabli.
- Le mtime de `config.json` indique quand les cookies ont été saisis, pas leur validité réelle (logout possible avant 30 jours).
- `fsync` du dossier est best-effort et peut être ignoré sur certains systèmes de fichiers.
- Au-delà de ~4 comptes, le plafond de 2 claims par run et le `TimeoutStartSec=20min` deviennent un goulot ; à traiter seulement avec des mesures réelles.
