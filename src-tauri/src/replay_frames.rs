//! Reads single scans of the finished map the runtime announced.
//!
//! The page keeps its own playback clock and asks for scans by position. It
//! never names a file: only the replay the runtime last reported ready is
//! read. The layout is documented in `runtime/replay_cache.py`.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde_json::Value;

const MAGIC: &[u8; 8] = b"VYRAREPL";
const SCHEMA: u32 = 1;
const ENTRY_BYTES: u64 = 60;
const MAX_META_BYTES: u32 = 1024 * 1024;
const MAX_PAYLOAD_BYTES: u32 = 32 * 1024 * 1024;

#[derive(Default)]
pub(crate) struct ReplayFrames(Mutex<Option<PathBuf>>);

impl ReplayFrames {
    /// Follow the status events; anything else is ignored.
    pub(crate) fn observe(&self, payload: &Value) {
        let Some(build) = payload.get("auto_replay") else {
            return;
        };
        let ready = build.get("state").and_then(Value::as_str) == Some("ready");
        let path = build.get("path").and_then(Value::as_str).unwrap_or("");
        if let Ok(mut current) = self.0.lock() {
            *current = (ready && !path.is_empty()).then(|| PathBuf::from(path));
        }
    }

    pub(crate) fn read(&self, position: u32) -> Result<Vec<u8>, String> {
        let path = self
            .0
            .lock()
            .map_err(|_| "replay registry lock poisoned".to_owned())?
            .clone()
            .ok_or("no finished map is open")?;
        read_packet(&path, position).map_err(|error| format!("cannot read the saved map: {error}"))
    }
}

/// One scan as an aligned VYRA packet, like the live visualization transport.
fn read_packet(path: &Path, position: u32) -> Result<Vec<u8>, String> {
    let io = |error: std::io::Error| error.to_string();
    let mut file = File::open(path).map_err(io)?;
    let mut head = [0_u8; 16];
    file.read_exact(&mut head).map_err(io)?;
    if &head[..8] != MAGIC || le32(&head, 8) != SCHEMA {
        return Err("not a Veyra replay file of this version".to_owned());
    }
    let table = 16 + u64::from(le32(&head, 12));
    file.seek(SeekFrom::Start(table)).map_err(io)?;
    let mut count = [0_u8; 4];
    file.read_exact(&mut count).map_err(io)?;
    if position >= u32::from_le_bytes(count) {
        return Err(format!("there is no scan {position}"));
    }
    file.seek(SeekFrom::Start(
        table + 4 + u64::from(position) * ENTRY_BYTES,
    ))
    .map_err(io)?;
    let mut entry = [0_u8; ENTRY_BYTES as usize];
    file.read_exact(&mut entry).map_err(io)?;
    let (meta_bytes, payload_bytes) = (le32(&entry, 4), le32(&entry, 8));
    if meta_bytes > MAX_META_BYTES || payload_bytes > MAX_PAYLOAD_BYTES {
        return Err(format!("scan {position} exceeds the size limit"));
    }
    let padded = (meta_bytes as usize + 3) & !3;
    let mut packet = vec![b' '; 16 + padded + payload_bytes as usize];
    packet[..4].copy_from_slice(b"VYRA");
    packet[4..6].copy_from_slice(&1_u16.to_le_bytes());
    packet[6..8].copy_from_slice(&2_u16.to_le_bytes());
    packet[8..12].copy_from_slice(&(padded as u32).to_le_bytes());
    packet[12..16].copy_from_slice(&payload_bytes.to_le_bytes());
    file.seek(SeekFrom::Start(le64(&entry, 12))).map_err(io)?;
    file.read_exact(&mut packet[16..16 + meta_bytes as usize])
        .map_err(io)?;
    file.seek(SeekFrom::Start(le64(&entry, 20))).map_err(io)?;
    file.read_exact(&mut packet[16 + padded..]).map_err(io)?;
    Ok(packet)
}

fn le32(bytes: &[u8], at: usize) -> u32 {
    u32::from_le_bytes(bytes[at..at + 4].try_into().expect("four bytes"))
}

fn le64(bytes: &[u8], at: usize) -> u64 {
    u64::from_le_bytes(bytes[at..at + 8].try_into().expect("eight bytes"))
}

#[cfg(test)]
mod tests {
    use super::ReplayFrames;
    use serde_json::json;

    /// Two scans, laid out as `ReplayWriter` does.
    fn replay_file(name: &str) -> std::path::PathBuf {
        let (header, meta) = (b"{\"a\":1}", b"{\"index\":0}");
        let blobs = 16 + header.len() as u64 + 4 + 2 * 60;
        let mut file = b"VYRAREPL".to_vec();
        file.extend(1_u32.to_le_bytes());
        file.extend((header.len() as u32).to_le_bytes());
        file.extend(header);
        file.extend(2_u32.to_le_bytes());
        for index in 0..2_u32 {
            let start = blobs + u64::from(index) * (meta.len() as u64 + 8);
            file.extend(index.to_le_bytes());
            file.extend((meta.len() as u32).to_le_bytes());
            file.extend(8_u32.to_le_bytes());
            file.extend(start.to_le_bytes());
            file.extend((start + meta.len() as u64).to_le_bytes());
            file.extend([0; 32]);
        }
        for index in 0..2_u8 {
            file.extend(meta);
            file.extend([index + 7; 8]);
        }
        let path = std::env::temp_dir().join(format!("veyra-{name}-{}", std::process::id()));
        std::fs::write(&path, file).unwrap();
        path
    }

    #[test]
    fn reads_the_announced_map_by_position() {
        let path = replay_file("frames");
        let frames = ReplayFrames::default();
        assert!(frames.read(0).unwrap_err().contains("no finished map"));
        frames.observe(
            &json!({"type": "status", "auto_replay": {"state": "ready", "path": path.to_str()}}),
        );
        let packet = frames.read(1).unwrap();
        assert_eq!(&packet[..8], b"VYRA\x01\x00\x02\x00");
        let meta = u32::from_le_bytes(packet[8..12].try_into().unwrap()) as usize;
        assert_eq!((16 + meta) % 4, 0, "float payload must be aligned");
        let read: serde_json::Value = serde_json::from_slice(&packet[16..16 + meta]).unwrap();
        assert_eq!(read["index"], 0);
        assert_eq!(&packet[16 + meta..], &[8; 8]);
        assert!(frames.read(2).unwrap_err().contains("no scan 2"));
        frames.observe(&json!({"type": "telemetry"}));
        assert!(frames.read(0).is_ok(), "other events leave the map open");
        frames.observe(&json!({"type": "status", "auto_replay": {"state": "preparing"}}));
        assert!(frames.read(0).is_err(), "a new build closes the old map");
        std::fs::remove_file(path).unwrap();
    }

    #[test]
    fn refuses_other_and_truncated_files() {
        let path = replay_file("bad");
        let good = std::fs::read(&path).unwrap();
        let frames = ReplayFrames::default();
        frames.observe(&json!({"auto_replay": {"state": "ready", "path": path.to_str()}}));
        std::fs::write(&path, &good[..good.len() - 1]).unwrap();
        assert!(frames.read(1).is_err());
        std::fs::write(&path, b"something else entirely").unwrap();
        assert!(frames.read(0).unwrap_err().contains("not a Veyra replay"));
        std::fs::remove_file(path).unwrap();
    }
}
