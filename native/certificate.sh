#!/bin/bash
# Makes a certificate for app.spec to sign the app with, once. With it macOS takes each new build for the same app and keeps
# its permissions. It stays in your Keychain, its key cannot be taken out again, and it is trusted for nothing.
set -euo pipefail
name='I Am Not Skydive (this Mac)'
if security find-identity -p codesigning | grep -qF "\"$name\""; then
    echo "There is one already."
    exit
fi
umask 077
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
cat > "$folder/request" <<END
[req]
distinguished_name = who
x509_extensions = use
prompt = no
[who]
CN = $name
[use]
basicConstraints = critical, CA:false
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
END
/usr/bin/openssl rand -hex 24 > "$folder/word"
/usr/bin/openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes -config "$folder/request" -keyout "$folder/key" -out "$folder/certificate" 2> /dev/null
/usr/bin/openssl pkcs12 -export -name "$name" -inkey "$folder/key" -in "$folder/certificate" -passout "file:$folder/word" -out "$folder/both.p12"
security import "$folder/both.p12" -x -P "$(cat "$folder/word")" -T /usr/bin/codesign
