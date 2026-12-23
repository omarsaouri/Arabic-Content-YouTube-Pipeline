#!/usr/bin/env bash
# Source after toolchain.sh. Keep project tools first and only known Mac CLI
# locations; launchd does not read interactive shell startup files.
export PATH="$TOOLCHAIN/bin:/usr/bin:/bin:$HOME/.local/bin:$HOME/.nvm/versions/node/v24.24.0/bin:$HOME/.nvm/versions/node/v20.19.3/bin"
