#!/usr/bin/env bash
# Create the Secrets the schmidtdse proxy needs, copied from biodiversity.
# Prints names only, never values. Safe to re-run; it overwrites the copies.
#
#   set -a; . ~/.env; set +a                # provides SCHMIDTDSE_OPENROUTER_KEY
#   ./schmidtdse/make-secrets.sh            # dry run: report what would change
#   ./schmidtdse/make-secrets.sh --apply
#
# OpenRouter: schmidtdse has its own OpenRouter key, so its spend is billed and
# capped apart from biodiversity's. It comes from SCHMIDTDSE_OPENROUTER_KEY.
#
# Client keys, two kinds:
# - Namespace keys: one per tier, shared by the apps that have no key of their
#   own. They live in schmidtdse/open-llm-proxy-namespace-keys, one entry per
#   tier, named for the tier (`public`, `private`, `bosl-private`); each is
#   issued as `<tier>/schmidtdse`. An app gets a private-side key only if it sits
#   behind a login. Each app's nginx sends `X-Glen-App`, logged as `app`.
# - App keys (#266): the apps in APP_KEYS also get in with the token they already
#   send to geo-query, from schmidtdse/duckdb-mcp-tokens. The proxy then logs the
#   app's own name as `key_name`. Its tier comes from `identities` in config.json.
#   This attributes calls; it does not keep apps apart, since every pod in a
#   namespace can read every Secret in it.
set -euo pipefail

APP_KEYS="bosl-high-seas-private cacao-internal coasts tpl-internal wallacea-internal"
CONFIG="$(dirname "$0")/../config.json"

SRC=biodiversity
DST=schmidtdse
APPLY=false
[[ "${1:-}" == "--apply" ]] && APPLY=true
DRY=(--dry-run=server)
$APPLY && DRY=()

ctx=$(kubectl config current-context)
echo "kubectl context: $ctx   $SRC -> $DST   apply=$APPLY"

# Keep only what defines the Secret; drop namespace and server-set metadata.
strip() {
  python3 -c 'import json,sys
o=json.load(sys.stdin)
print(json.dumps({"apiVersion":"v1","kind":"Secret","type":o.get("type","Opaque"),
                  "metadata":{"name":o["metadata"]["name"]},"data":o["data"]}))'
}

# 1. OpenRouter: schmidtdse's own key, never biodiversity's.
: "${SCHMIDTDSE_OPENROUTER_KEY:?set SCHMIDTDSE_OPENROUTER_KEY (see ~/.env)}"
kubectl -n "$DST" create secret generic openrouter-key \
  --from-literal=OPENROUTER_KEY="$SCHMIDTDSE_OPENROUTER_KEY" --dry-run=client -o yaml \
  | kubectl -n "$DST" apply "${DRY[@]}" -f - >/dev/null
echo "set secret/openrouter-key from SCHMIDTDSE_OPENROUTER_KEY"

# 2. Nimbus, copied whole. (Logs use rustfs-logs-write, minted by glen-ops for
#    this bucket only; the general NRP `aws` credential is not copied.)
for s in nimbus-api-key; do
  kubectl -n "$SRC" get secret "$s" -o json | strip \
    | kubectl -n "$DST" apply "${DRY[@]}" -f - >/dev/null
  echo "copied secret/$s"
done

# 3. open-llm-proxy-secrets already exists in schmidtdse (cache-salt,
#    nrp-api-key, proxy-key). Add the keys it lacks; leave the rest alone,
#    since app nginx configs may read proxy-key from it.
for k in client-ip-salt redis-password; do
  v=$(kubectl -n "$SRC" get secret open-llm-proxy-secrets -o jsonpath="{.data.$k}")
  kubectl -n "$DST" patch secret open-llm-proxy-secrets "${DRY[@]}" --type merge \
    -p "{\"data\":{\"$k\":\"$v\"}}" >/dev/null
  echo "set open-llm-proxy-secrets/$k"
done

# 4. Client keys: every tier key in the namespace Secret, named <tier>/schmidtdse
#    so key_name in the logs shows namespace and tier, then each app's own token.
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
kubectl -n "$DST" get secret open-llm-proxy-namespace-keys -o json \
  | python3 -c 'import json,sys,base64
d=json.load(sys.stdin)["data"]
for tier in sorted(d):
    v=base64.b64decode(d[tier]).decode().strip()
    assert len(v)>=32 and ":" not in v and "\n" not in v, tier
    print(f"{tier}/schmidtdse:{v}")' > "$tmp/keys"
kubectl -n "$DST" get secret duckdb-mcp-tokens -o json \
  | python3 -c 'import json,sys,base64
d=json.load(sys.stdin)["data"]
tiers=json.load(open(sys.argv[1]))["identities"]
taken={l.rstrip("\n").split(":",1)[1] for l in open(sys.argv[2])}
for app in sys.argv[3:]:
    v=base64.b64decode(d[app]).decode().strip()
    assert len(v)>=32 and ":" not in v and "\n" not in v, app
    assert v not in taken, f"{app} shares its token with another key"
    taken.add(v)
    print(f"{tiers[app]}/{app}:{v}")' "$CONFIG" "$tmp/keys" $APP_KEYS > "$tmp/app-keys"
cat "$tmp/app-keys" >> "$tmp/keys"
cut -d: -f1 "$tmp/keys" | sed 's/^/client key: /'

kubectl -n "$DST" create secret generic open-llm-proxy-client-keys \
  --from-file=keys="$tmp/keys" --dry-run=client -o yaml \
  | kubectl -n "$DST" apply "${DRY[@]}" -f - >/dev/null
echo "wrote open-llm-proxy-client-keys ($(wc -l < "$tmp/keys") keys)"
