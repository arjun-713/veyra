#[cfg(unix)]
use std::fs::OpenOptions;
use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};

use crate::control::{serve_listener_with_event_sink, RuntimeController, RuntimeEventSink};
use crate::supervisor::RuntimeEvent;

const TOKEN_BYTES: usize = 32;
const TOKEN_FILE: &str = "control.token";
const DISCOVERY_FILE: &str = "control.json";

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ClientConfig {
    pub(crate) endpoint: SocketAddr,
    pub(crate) token_file: PathBuf,
}

#[derive(Debug, thiserror::Error)]
pub(crate) enum ControlHostError {
    #[error("control endpoint is invalid: {0}")]
    InvalidEndpoint(String),
    #[error("control token file is invalid: {0}")]
    InvalidTokenFile(String),
    #[error("cannot create protected control storage: {0}")]
    Storage(#[source] io::Error),
    #[error("cannot generate a cryptographically strong control secret: {0}")]
    Entropy(#[source] io::Error),
    #[error("cannot bind the local control daemon: {0}")]
    Bind(#[source] io::Error),
    #[error("control daemon stopped during startup: {0}")]
    Start(String),
}

pub(crate) struct ControlHost {
    config: ClientConfig,
    thread: Option<JoinHandle<Result<(), String>>>,
    secret: Option<String>,
    owns_daemon: bool,
    persisted: bool,
    event_relay: Option<Arc<Mutex<EventRelay>>>,
}

const MAX_CONTROL_EVENTS: usize = 64;

#[derive(Default)]
struct EventRelay {
    control: std::collections::VecDeque<RuntimeEvent>,
    status: Option<RuntimeEvent>,
    telemetry: Option<RuntimeEvent>,
    visualization: Option<RuntimeEvent>,
}

impl EventRelay {
    fn push(&mut self, event: RuntimeEvent) {
        match event
            .metadata
            .get("type")
            .and_then(serde_json::Value::as_str)
        {
            Some("status") => self.status = Some(event),
            Some("telemetry") => self.telemetry = Some(event),
            Some("visualization") => self.visualization = Some(event),
            _ => {
                if self.control.len() >= MAX_CONTROL_EVENTS {
                    self.control.pop_front();
                }
                self.control.push_back(event);
            }
        }
    }

    fn drain(&mut self) -> Vec<RuntimeEvent> {
        let mut events = self.control.drain(..).collect::<Vec<_>>();
        events.extend(self.status.take());
        events.extend(self.telemetry.take());
        events.extend(self.visualization.take());
        events
    }
}

impl ControlHost {
    pub(crate) fn start(repo: PathBuf, config_dir: &Path) -> Result<Self, ControlHostError> {
        Self::launch_owned(repo, config_dir)
    }

    pub(crate) fn config(&self) -> &ClientConfig {
        &self.config
    }

    pub(crate) fn join_after_shutdown(&mut self) -> Result<(), String> {
        if let Some(thread) = self.thread.take() {
            match thread.join() {
                Ok(result) => result,
                Err(_) => Err("control daemon thread panicked".to_owned()),
            }
        } else {
            Ok(())
        }
    }

    pub(crate) fn drain_events(&self) -> Vec<RuntimeEvent> {
        self.event_relay
            .as_ref()
            .and_then(|relay| relay.lock().ok().map(|mut relay| relay.drain()))
            .unwrap_or_default()
    }

    fn stop_and_join(&mut self) -> Result<(), String> {
        if let Some(secret) = self.secret.as_deref() {
            let mut client = crate::control::ControlClient::from_endpoint_and_token(
                self.config.endpoint,
                secret,
            )
            .map_err(|error| error.to_string())?;
            let _ = client.request("shutdown", serde_json::json!({}));
        }
        self.join_after_shutdown()
    }

    fn launch_owned(repo: PathBuf, config_dir: &Path) -> Result<Self, ControlHostError> {
        let secret = generate_secret()?;
        let listener = TcpListener::bind(SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 0))
            .map_err(ControlHostError::Bind)?;
        let endpoint = listener.local_addr().map_err(ControlHostError::Bind)?;
        let token_file = config_dir.join(TOKEN_FILE);
        let discovery_file = config_dir.join(DISCOVERY_FILE);

        persist_credentials(&token_file, &discovery_file, endpoint, &secret)?;
        validate_external_config(&endpoint.to_string(), &token_file)?;
        let daemon_secret = secret.clone();
        let event_relay = Arc::new(Mutex::new(EventRelay::default()));
        let daemon_relay = Arc::clone(&event_relay);
        let event_sink: RuntimeEventSink = Arc::new(move |event| {
            if let Ok(mut relay) = daemon_relay.lock() {
                relay.push(event);
            }
        });
        let thread = thread::Builder::new()
            .name("veyra-control-daemon".to_owned())
            .spawn(move || {
                serve_listener_with_event_sink(
                    listener,
                    RuntimeController::new(repo),
                    daemon_secret,
                    Some(event_sink),
                )
                .map_err(|error| error.to_string())
            })
            .map_err(|error| ControlHostError::Start(error.to_string()))?;

        Ok(Self {
            config: ClientConfig {
                endpoint,
                token_file,
            },
            thread: Some(thread),
            secret: Some(secret),
            owns_daemon: true,
            persisted: true,
            event_relay: Some(event_relay),
        })
    }
}

impl Drop for ControlHost {
    fn drop(&mut self) {
        if self.owns_daemon {
            let _ = self.stop_and_join();
        }
        if self.persisted {
            let _ = fs::remove_file(&self.config.token_file);
            let _ = fs::remove_file(self.config.token_file.with_file_name(DISCOVERY_FILE));
        }
    }
}

pub(crate) fn validate_external_config(
    endpoint: &str,
    token_file: &Path,
) -> Result<ClientConfig, ControlHostError> {
    let endpoint = endpoint
        .parse::<SocketAddr>()
        .map_err(|error| ControlHostError::InvalidEndpoint(error.to_string()))?;
    if !endpoint.ip().is_loopback() || endpoint.ip().is_unspecified() {
        return Err(ControlHostError::InvalidEndpoint(
            "endpoint must be a loopback address".to_owned(),
        ));
    }
    validate_token_file(token_file)?;
    Ok(ClientConfig {
        endpoint,
        token_file: token_file.to_path_buf(),
    })
}

fn persist_credentials(
    token_file: &Path,
    discovery_file: &Path,
    endpoint: SocketAddr,
    secret: &str,
) -> Result<(), ControlHostError> {
    fs::create_dir_all(token_file.parent().unwrap_or_else(|| Path::new(".")))
        .map_err(ControlHostError::Storage)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(
            token_file.parent().unwrap_or_else(|| Path::new(".")),
            fs::Permissions::from_mode(0o700),
        )
        .map_err(ControlHostError::Storage)?;
    }
    write_protected_file(token_file, secret.as_bytes())?;
    let discovery = format!(
        "{{\"schema_version\":1,\"endpoint\":\"{endpoint}\",\"token_file\":{}}}\n",
        serde_json::to_string(token_file.to_string_lossy().as_ref()).expect("path string")
    );
    write_protected_file(discovery_file, discovery.as_bytes())
}

fn write_protected_file(path: &Path, contents: &[u8]) -> Result<(), ControlHostError> {
    let mut file = create_private_file(path).map_err(ControlHostError::Storage)?;
    file.write_all(contents)
        .map_err(ControlHostError::Storage)?;
    file.sync_all().map_err(ControlHostError::Storage)
}

#[cfg(unix)]
fn create_private_file(path: &Path) -> io::Result<File> {
    use std::os::unix::fs::OpenOptionsExt;
    OpenOptions::new()
        .create(true)
        .truncate(true)
        .write(true)
        .mode(0o600)
        .open(path)
}

/// Creates the file with an access list naming only its owner and the system,
/// and inheriting nothing from the folder: the Windows equivalent of 0600.
#[cfg(windows)]
fn create_private_file(path: &Path) -> io::Result<File> {
    use std::ffi::c_void;
    use std::os::windows::{ffi::OsStrExt, io::FromRawHandle};

    #[repr(C)]
    struct SecurityAttributes {
        length: u32,
        descriptor: *mut c_void,
        inherit_handle: i32,
    }
    #[link(name = "advapi32")]
    extern "system" {
        fn ConvertStringSecurityDescriptorToSecurityDescriptorW(
            text: *const u16,
            revision: u32,
            descriptor: *mut *mut c_void,
            size: *mut u32,
        ) -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateFileW(
            name: *const u16,
            access: u32,
            share: u32,
            security: *const SecurityAttributes,
            disposition: u32,
            flags: u32,
            template: *mut c_void,
        ) -> *mut c_void;
        fn LocalFree(memory: *mut c_void) -> *mut c_void;
    }
    const GENERIC_WRITE: u32 = 0x4000_0000;
    const CREATE_NEW: u32 = 1;
    const FILE_ATTRIBUTE_NORMAL: u32 = 0x80;

    // Reopening an old file would keep its old access list.
    match fs::remove_file(path) {
        Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
        _ => {}
    }
    let name: Vec<u16> = path.as_os_str().encode_wide().chain([0]).collect();
    let rules: Vec<u16> = "D:P(A;;FA;;;OW)(A;;FA;;;SY)"
        .encode_utf16()
        .chain([0])
        .collect();
    let mut descriptor = std::ptr::null_mut();
    // SAFETY: both strings are NUL-terminated and outlive the calls, the
    // descriptor is freed once, and the handle is owned only by the `File`.
    unsafe {
        if ConvertStringSecurityDescriptorToSecurityDescriptorW(
            rules.as_ptr(),
            1,
            &mut descriptor,
            std::ptr::null_mut(),
        ) == 0
        {
            return Err(io::Error::last_os_error());
        }
        let security = SecurityAttributes {
            length: std::mem::size_of::<SecurityAttributes>() as u32,
            descriptor,
            inherit_handle: 0,
        };
        let handle = CreateFileW(
            name.as_ptr(),
            GENERIC_WRITE,
            0,
            &security,
            CREATE_NEW,
            FILE_ATTRIBUTE_NORMAL,
            std::ptr::null_mut(),
        );
        let error = io::Error::last_os_error();
        LocalFree(descriptor);
        if handle as isize == -1 {
            return Err(error);
        }
        Ok(File::from_raw_handle(handle))
    }
}

#[cfg(not(any(unix, windows)))]
fn create_private_file(_path: &Path) -> io::Result<File> {
    Err(io::Error::new(
        io::ErrorKind::PermissionDenied,
        "protected discovery storage is not implemented on this platform",
    ))
}

fn validate_token_file(path: &Path) -> Result<(), ControlHostError> {
    if !path.is_absolute() {
        return Err(ControlHostError::InvalidTokenFile(
            "path must be absolute".to_owned(),
        ));
    }
    let metadata = fs::metadata(path)
        .map_err(|error| ControlHostError::InvalidTokenFile(error.to_string()))?;
    if !metadata.is_file() {
        return Err(ControlHostError::InvalidTokenFile(
            "path must refer to a regular file".to_owned(),
        ));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if metadata.permissions().mode() & 0o077 != 0 {
            return Err(ControlHostError::InvalidTokenFile(
                "file permissions must deny group and other access".to_owned(),
            ));
        }
    }
    let mut token = String::new();
    File::open(path)
        .and_then(|mut file| file.read_to_string(&mut token))
        .map_err(|error| ControlHostError::InvalidTokenFile(error.to_string()))?;
    while token.ends_with(['\r', '\n']) {
        token.pop();
    }
    if !(32..=256).contains(&token.len()) || !token.bytes().all(|byte| byte.is_ascii_graphic()) {
        return Err(ControlHostError::InvalidTokenFile(
            "token must contain 32-256 printable ASCII bytes".to_owned(),
        ));
    }
    Ok(())
}

fn generate_secret() -> Result<String, ControlHostError> {
    let mut bytes = [0u8; TOKEN_BYTES];
    #[cfg(unix)]
    {
        File::open("/dev/urandom")
            .and_then(|mut file| file.read_exact(&mut bytes))
            .map_err(ControlHostError::Entropy)?;
    }
    #[cfg(windows)]
    unsafe {
        #[link(name = "advapi32")]
        extern "system" {
            fn SystemFunction036(buffer: *mut u8, length: u32) -> u8;
        }
        if SystemFunction036(bytes.as_mut_ptr(), bytes.len() as u32) == 0 {
            return Err(ControlHostError::Entropy(io::Error::last_os_error()));
        }
    }
    #[cfg(not(any(unix, windows)))]
    return Err(ControlHostError::Entropy(io::Error::new(
        io::ErrorKind::Unsupported,
        "secure operating-system randomness is unavailable",
    )));

    let mut secret = String::with_capacity(TOKEN_BYTES * 2);
    for byte in bytes {
        use std::fmt::Write as _;
        write!(&mut secret, "{byte:02x}").expect("writing to String cannot fail");
    }
    Ok(secret)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::supervisor::RuntimeEvent;
    use serde_json::json;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_file(name: &str) -> PathBuf {
        std::env::temp_dir().join(format!("veyra-control-host-{name}-{}", std::process::id()))
    }

    #[test]
    fn external_config_rejects_non_loopback_and_relative_tokens() {
        let error = validate_external_config("0.0.0.0:1234", Path::new("token"))
            .expect_err("unspecified endpoint must be rejected first");
        assert!(matches!(error, ControlHostError::InvalidEndpoint(_)));
    }

    #[cfg(unix)]
    #[test]
    fn external_config_requires_private_token_file() {
        use std::os::unix::fs::PermissionsExt;
        let path = temp_file("permissions");
        fs::write(&path, "a".repeat(32)).unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        let error = validate_external_config("127.0.0.1:1234", &path).unwrap_err();
        assert!(matches!(error, ControlHostError::InvalidTokenFile(_)));
        let _ = fs::remove_file(path);
    }

    #[test]
    fn generated_secret_is_printable_and_bounded() {
        let secret = generate_secret().unwrap();
        assert_eq!(secret.len(), TOKEN_BYTES * 2);
        assert!(secret.bytes().all(|byte| byte.is_ascii_graphic()));
    }

    #[test]
    fn launch_storage_contains_no_secret_in_discovery_record() {
        let root = temp_file(&format!(
            "storage-{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        fs::create_dir_all(&root).unwrap();
        let token = root.join(TOKEN_FILE);
        let discovery = root.join(DISCOVERY_FILE);
        persist_credentials(
            &token,
            &discovery,
            "127.0.0.1:1234".parse().unwrap(),
            &"a".repeat(64),
        )
        .unwrap();
        let record = fs::read_to_string(discovery).unwrap();
        assert!(!record.contains(&"a".repeat(64)));
        validate_token_file(&token).unwrap();
        #[cfg(windows)]
        {
            let output = std::process::Command::new("icacls")
                .arg(&token)
                .output()
                .unwrap();
            let access = String::from_utf8_lossy(&output.stdout);
            assert!(output.status.success(), "{access}");
            assert!(!access.contains("(I)"), "inherited access: {access}");
            for group in ["Everyone", "BUILTIN\\Users", "Authenticated Users"] {
                assert!(!access.contains(group), "{group} has access: {access}");
            }
        }
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn event_relay_coalesces_latest_high_rate_events_without_corrupting_visualization() {
        let mut relay = EventRelay::default();
        relay.push(RuntimeEvent {
            metadata: json!({"type": "telemetry", "sequence": 1}),
            payload: vec![],
        });
        relay.push(RuntimeEvent {
            metadata: json!({"type": "visualization", "generation": 1}),
            payload: vec![1, 2],
        });
        relay.push(RuntimeEvent {
            metadata: json!({"type": "telemetry", "sequence": 2}),
            payload: vec![],
        });
        relay.push(RuntimeEvent {
            metadata: json!({"type": "visualization", "generation": 2}),
            payload: vec![3, 4, 5],
        });

        let events = relay.drain();

        assert_eq!(events.len(), 2);
        assert_eq!(events[0].metadata["sequence"], 2);
        assert_eq!(events[1].metadata["generation"], 2);
        assert_eq!(events[1].payload, vec![3, 4, 5]);
        assert!(relay.drain().is_empty());
    }
}
