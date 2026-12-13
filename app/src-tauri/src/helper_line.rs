//! Test support: reading a pid that a helper process (this test executable run again) reports on stdout.
//!
//! With `--test-threads=1` libtest prints `test <name> ... ` without a newline before the test runs, so the helper's own
//! line arrives as `test job::tests::job_helper_process ... <marker>1234`. The marker is therefore searched anywhere in the line.
#![cfg(test)]

use std::io::{BufRead, BufReader, Read};
use std::sync::mpsc;
use std::time::Duration;

/// The text the helper prints right before the pid.
pub const MARKER: &str = "@@copperem-grandchild-pid=";

/// The pid that follows `MARKER` anywhere in `line`.
pub fn parse_pid(line: &str) -> Option<u32> {
    let (_, rest) = line.split_once(MARKER)?;
    rest.trim().parse().ok()
}

/// Reads `out` on its own thread until a line carries the marker; gives up after `timeout`. The thread then keeps
/// draining until the pipe closes, so the helper never gets a broken pipe (and ends when the caller ends the helper).
pub fn read_pid<R: Read + Send + 'static>(out: R, timeout: Duration) -> Result<u32, String> {
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        let mut sent = false;
        for line in BufReader::new(out).lines() {
            let Ok(line) = line else { break };
            if !sent {
                if let Some(pid) = parse_pid(&line) {
                    sent = true;
                    let _ = tx.send(pid);
                }
            }
        }
    });
    rx.recv_timeout(timeout).map_err(|e| format!("the helper did not report its grandchild (waited up to {timeout:?}): {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_pid_is_found_after_the_libtest_prefix() {
        let line = format!("test job::tests::job_helper_process ... {MARKER}1234");
        assert_eq!(parse_pid(&line), Some(1234));
        assert_eq!(parse_pid(&format!("{MARKER}77")), Some(77));
        assert_eq!(parse_pid("test job::tests::job_helper_process ... "), None);
        assert_eq!(parse_pid(&format!("noise {MARKER}x")), None);
    }

    #[test]
    fn read_pid_skips_noise_and_keeps_draining() {
        let text = format!("running 1 test\ntest a::b ... {MARKER}4242\nmore\n");
        assert_eq!(read_pid(std::io::Cursor::new(text.into_bytes()), Duration::from_secs(5)), Ok(4242));
    }

    #[test]
    fn read_pid_times_out_when_nothing_is_reported() {
        // a reader that blocks (as a helper that never prints would)
        struct Stuck(mpsc::Receiver<()>);
        impl Read for Stuck {
            fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
                let _ = self.0.recv();
                Ok(0)
            }
        }
        let (keep, rx) = mpsc::channel();
        let started = std::time::Instant::now();
        let r = read_pid(Stuck(rx), Duration::from_millis(300));
        assert!(r.unwrap_err().contains("did not report"));
        assert!(started.elapsed() < Duration::from_secs(5));
        drop(keep);
    }

    #[test]
    fn read_pid_fails_when_the_pipe_closes_without_a_pid() {
        assert!(read_pid(std::io::Cursor::new(b"nothing\n".to_vec()), Duration::from_secs(5)).is_err());
    }
}
