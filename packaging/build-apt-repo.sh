#!/usr/bin/env bash
# Builds a signed APT repository in ./public.
# The signing key must already be in the GPG keyring (the workflow imports it).
set -euo pipefail
cd "$(dirname "$0")/.."
umask 022

bash packaging/build-deb.sh
rm -rf public
mkdir -p public/pool/main
mv tuxdeck_*_all.deb public/pool/main/

cd public
# The package is architecture independent, so list it for both common CPUs.
for arch in amd64 arm64; do
    dir="dists/stable/main/binary-$arch"
    mkdir -p "$dir"
    apt-ftparchive packages pool/main > "$dir/Packages"
    gzip -9 -n -k "$dir/Packages"
done
apt-ftparchive \
    -o APT::FTPArchive::Release::Origin=TuxDeck \
    -o APT::FTPArchive::Release::Label=TuxDeck \
    -o APT::FTPArchive::Release::Suite=stable \
    -o APT::FTPArchive::Release::Codename=stable \
    -o APT::FTPArchive::Release::Components=main \
    -o "APT::FTPArchive::Release::Architectures=amd64 arm64" \
    release dists/stable > ../Release.tmp
mv ../Release.tmp dists/stable/Release

gpg --batch --yes --clearsign -o dists/stable/InRelease dists/stable/Release
gpg --batch --yes --armor --detach-sign -o dists/stable/Release.gpg dists/stable/Release
gpg --batch --export > tuxdeck.gpg
touch .nojekyll
echo "<!doctype html><title>TuxDeck APT repository</title><p>Install instructions: https://github.com/Alpha1ne/TuxDeck" > index.html
