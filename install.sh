#!/bin/sh
# Builds the signer, then links the CLI and the skill from this checkout, so a pull and a new install.sh
# update all three.
set -eu
repo=$(cd "$(dirname "$0")" && pwd)

# The signer reaches the keychain key it imported only while its code signature stays the same: an
# Apple Development identity keeps it the same across builds. Ad hoc, the keychain asks again after
# every build (and an unattended run waits on that prompt).
# ASCO_SIGNER_ID names the signer in its signature: keep it the same once a key is imported.
signer_id=${ASCO_SIGNER_ID:-asco-kit.signer}
if ! built=$(xcrun swiftc -O "$repo/signer/asco-signer.swift" -o "$repo/bin/asco-signer" 2>&1); then
    echo "$built" >&2
    echo "asco-signer didn't build: Xcode's Swift is needed (xcode-select --install)" >&2
    exit 1
fi
identity=$(security find-identity -v -p codesigning | sed -n 's/.*"\(Apple Development: .*\)"/\1/p' | head -1)
if [ -n "$identity" ]; then
    codesign --force -s "$identity" -i "$signer_id" "$repo/bin/asco-signer"
    echo "asco-signer signed by $identity"
else
    codesign --force -s - -i "$signer_id" "$repo/bin/asco-signer"
    echo "asco-signer signed ad hoc: no Apple Development identity, the keychain will ask after each build"
fi

mkdir -p "$HOME/.local/bin" "$HOME/.claude/skills"
ln -sfn "$repo/bin/asco" "$HOME/.local/bin/asco"
ln -sfn "$repo/skill/asco" "$HOME/.claude/skills/asco"
mkdir -p "$HOME/.config/asco"
chmod 700 "$HOME/.config/asco"

echo "asco → $HOME/.local/bin/asco"
echo "skill → $HOME/.claude/skills/asco"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add $HOME/.local/bin to PATH" ;; esac
"$HOME/.local/bin/asco" doctor
