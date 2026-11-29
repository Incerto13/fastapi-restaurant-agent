# Shared by run-docker.dev.sh and run-local.dev.sh: make sure app.env holds
# your Cloudflare keys, asking for them if it doesn't (or if $1 is --set-keys).

ask_keys() {
  read -r -p "Cloudflare account ID: " account
  read -r -s -p "Cloudflare API token (not shown): " token
  echo
  if [ -z "$account" ] || [ -z "$token" ]; then
    echo "Both values are needed; app.env not changed." >&2
    exit 1
  fi
  # Written with owner-only permissions: the file holds your token.
  (umask 077 && printf 'CLOUDFLARE_ACCOUNT_ID=%s\nCLOUDFLARE_API_TOKEN=%s\n' "$account" "$token" > app.env)
  chmod 600 app.env
}

case "${1:-}" in
  "")
    if [ ! -f app.env ] || ! grep -q '^CLOUDFLARE_API_TOKEN=.' app.env; then
      echo "app.env needs your Cloudflare keys (Workers AI)."
      ask_keys
    fi
    ;;
  --set-keys)
    ask_keys
    ;;
  *)
    echo "usage: $0 [--set-keys]" >&2
    exit 2
    ;;
esac
