#!/bin/bash
# Double-click to install or update Star Renewals on this Mac.
cd "$(dirname "$0")" || exit 1
bash mac/install.sh
echo
read -r -p "Press Return to close this window. "
