//! Optional bring-your-own AI keys, stored only in the OS credential store
//! (macOS Keychain, Windows Credential Manager, Secret Service on Linux) via the
//! `keyring` crate. Keys are never written to files, logs or local storage.
//!
//! The webview reads a key only at the moment the user attaches it to a session;
//! the backend then holds it in that session's memory (ADR 0026, ADR 0030).

use crate::error::{NativeError, NativeResult};

/// Credential-store service name (matches the Tauri bundle identifier).
pub const SERVICE: &str = "ai.jugaad.desktop";
const MIN_KEY_LEN: usize = 20;
const MAX_KEY_LEN: usize = 300;

/// The credential-store account for a provider. Only known providers are accepted,
/// so the webview cannot read or overwrite arbitrary credentials.
pub fn account(provider: &str) -> NativeResult<&'static str> {
    match provider {
        "openai" => Ok("byok:openai"),
        "anthropic" => Ok("byok:anthropic"),
        other => Err(NativeError::InvalidArgument(format!(
            "unknown AI provider {other:?}"
        ))),
    }
}

/// Shape check only (no network call): printable ASCII without whitespace.
pub fn validate_key(key: &str) -> NativeResult<()> {
    let ok_len = (MIN_KEY_LEN..=MAX_KEY_LEN).contains(&key.len());
    let ok_chars = key.bytes().all(|b| b.is_ascii_graphic());
    if ok_len && ok_chars {
        Ok(())
    } else {
        Err(NativeError::InvalidArgument(
            "That does not look like an API key (20–300 printable characters, no spaces).".into(),
        ))
    }
}

/// Minimal credential-store interface, so the logic is testable without touching
/// the real OS keyring.
pub trait KeyStore: Send + Sync {
    fn set(&self, account: &str, secret: &str) -> NativeResult<()>;
    fn get(&self, account: &str) -> NativeResult<Option<String>>;
    fn delete(&self, account: &str) -> NativeResult<()>;
}

pub struct OsKeyStore;

fn keyring_error(e: keyring::Error) -> NativeError {
    NativeError::Keyring(e.to_string())
}

impl OsKeyStore {
    fn entry(account: &str) -> NativeResult<keyring::Entry> {
        keyring::Entry::new(SERVICE, account).map_err(keyring_error)
    }

    /// Whether a usable credential store exists on this machine.
    pub fn available() -> bool {
        keyring::Entry::store_status().is_ok()
    }
}

impl KeyStore for OsKeyStore {
    fn set(&self, account: &str, secret: &str) -> NativeResult<()> {
        Self::entry(account)?
            .set_password(secret)
            .map_err(keyring_error)
    }

    fn get(&self, account: &str) -> NativeResult<Option<String>> {
        match Self::entry(account)?.get_password() {
            Ok(s) => Ok(Some(s)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(e) => Err(keyring_error(e)),
        }
    }

    fn delete(&self, account: &str) -> NativeResult<()> {
        match Self::entry(account)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(e) => Err(keyring_error(e)),
        }
    }
}

pub fn save(store: &dyn KeyStore, provider: &str, key: &str) -> NativeResult<()> {
    let account = account(provider)?;
    let key = key.trim();
    validate_key(key)?;
    store.set(account, key)
}

pub fn has(store: &dyn KeyStore, provider: &str) -> NativeResult<bool> {
    Ok(store.get(account(provider)?)?.is_some())
}

pub fn read(store: &dyn KeyStore, provider: &str) -> NativeResult<String> {
    store
        .get(account(provider)?)?
        .ok_or_else(|| NativeError::InvalidArgument("No key is saved for that provider.".into()))
}

pub fn forget(store: &dyn KeyStore, provider: &str) -> NativeResult<()> {
    store.delete(account(provider)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::HashMap;
    use std::sync::Mutex;

    #[derive(Default)]
    struct MemStore(Mutex<HashMap<String, String>>);

    impl KeyStore for MemStore {
        fn set(&self, account: &str, secret: &str) -> NativeResult<()> {
            self.0
                .lock()
                .map_err(|_| NativeError::Internal("poisoned".into()))?
                .insert(account.into(), secret.into());
            Ok(())
        }
        fn get(&self, account: &str) -> NativeResult<Option<String>> {
            Ok(self
                .0
                .lock()
                .map_err(|_| NativeError::Internal("poisoned".into()))?
                .get(account)
                .cloned())
        }
        fn delete(&self, account: &str) -> NativeResult<()> {
            self.0
                .lock()
                .map_err(|_| NativeError::Internal("poisoned".into()))?
                .remove(account);
            Ok(())
        }
    }

    const KEY: &str = "sk-test-0123456789abcdefghij";

    #[test]
    fn round_trip_and_forget() {
        let s = MemStore::default();
        assert!(!has(&s, "openai").unwrap());
        save(&s, "openai", &format!("  {KEY}\n")).unwrap();
        assert!(has(&s, "openai").unwrap());
        assert_eq!(read(&s, "openai").unwrap(), KEY);
        assert!(!has(&s, "anthropic").unwrap());
        forget(&s, "openai").unwrap();
        assert!(!has(&s, "openai").unwrap());
        assert!(read(&s, "openai").is_err());
    }

    #[test]
    fn only_known_providers_and_plausible_keys() {
        let s = MemStore::default();
        assert!(save(&s, "../other-app", KEY).is_err());
        assert!(read(&s, "github").is_err());
        assert!(save(&s, "openai", "short").is_err());
        assert!(save(&s, "openai", "sk test with spaces 0123456789").is_err());
        assert!(save(&s, "openai", &"x".repeat(301)).is_err());
        assert!(s.0.lock().unwrap().is_empty());
    }
}
