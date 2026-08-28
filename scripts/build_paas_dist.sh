#!/bin/sh
set -eu

# Jenkins' generic build agent does not guarantee a Python interpreter.  Build
# the same allowlisted source bundle with Git and POSIX tools that are already
# required for checkout and archive handling.
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repo_root"

output=${1:-dist.tar.gz}
case "$output" in
    /* | .. | ../* | */../* | */..)
        echo "PAAS_DIST_OUTPUT_INVALID"
        exit 2
        ;;
esac

rm -f -- "$output"
git archive \
    --format=tar.gz \
    --output="$output" \
    HEAD \
    -- \
    .dockerignore \
    .env.paas.example \
    Dockerfile \
    README.md \
    main.py \
    pyproject.toml \
    uv.lock \
    apps \
    mysql_runtime \
    scripts \
    src

blocked_env=$(tar -tzf "$output" | awk '
    /(^|\/)\.env$/ { print; next }
    /(^|\/)\.env\./ && $0 !~ /(^|\/)\.env\.paas\.example$/ { print }
')
if [ -n "$blocked_env" ]; then
    rm -f -- "$output"
    echo "PAAS_DIST_SECRET_FILE_DETECTED"
    exit 2
fi

file_count=$(tar -tzf "$output" | awk '!/\/$/ { count++ } END { print count + 0 }')
total_bytes=$(wc -c < "$output" | tr -d ' ')
echo "PAAS_DIST_BUILD_PASSED files=$file_count archive_bytes=$total_bytes"
