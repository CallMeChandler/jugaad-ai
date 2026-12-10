# shellcheck shell=bash
# Source this file to use the project-local Rust toolchain (installed in .toolchain/
# without modifying ~/.cargo, ~/.rustup or shell rc files):
#   source scripts/toolchain-env.sh
# If you already have a system/user rustup installation, you do not need this.
_jugaad_root="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/.." && pwd)"
if [ -d "$_jugaad_root/.toolchain/cargo/bin" ]; then
  export RUSTUP_HOME="$_jugaad_root/.toolchain/rustup"
  export CARGO_HOME="$_jugaad_root/.toolchain/cargo"
  case ":$PATH:" in
    *":$CARGO_HOME/bin:"*) ;;
    *) export PATH="$CARGO_HOME/bin:$PATH" ;;
  esac
fi
unset _jugaad_root
