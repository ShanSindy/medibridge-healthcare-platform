#!/bin/sh
# Reads secrets from files (Docker/Compose secrets) into the environment variables the application
# expects, then starts the command. A secret value is never printed. For each NAME in the list, if
# NAME_FILE is set, NAME is read from that file; otherwise NAME is left as provided.
set -eu
for name in DB_PASSWORD JWT_SECRET_KEY; do
  eval "file=\${${name}_FILE:-}"
  if [ -n "$file" ]; then
    if [ ! -r "$file" ]; then
      echo "entrypoint: the file for $name is not readable" >&2
      exit 1
    fi
    value=$(cat "$file")
    export "$name=$value"
    unset "${name}_FILE"
  fi
done
exec "$@"
