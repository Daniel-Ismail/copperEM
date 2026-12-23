//! Windows: a Job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` that owns the app's process tree (R53c).
//!
//! The app starts the engine and the KiCad link, and a PyInstaller bootloader may start a child of its own. If the app
//! dies without running its shutdown code (crash, task manager, power-off of the session), nothing would signal them and
//! they would be orphaned. A job whose last handle is the app's own closes when the app process ends, and Windows then
//! terminates every process still in it.
//!
//! `tauri-plugin-shell`'s own job object (from `set_process_group`) is private and has no kill-on-close limit, and
//! putting the engine into a job after spawn would race with the bootloader starting its child. So the app puts
//! *itself* into the job at start-up: the engine, its child and anything they start inherit the membership at creation,
//! with no window. (Windows 8+ nests jobs, so the plugin's per-engine job keeps working inside this one.)
//!
//! Nothing here signals a process: closing the job is the only effect, and it happens at app exit or by the OS.
#![cfg(windows)]

use std::io;
use std::mem;

use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_BREAKAWAY_OK, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Threading::GetCurrentProcess;

/// An owned job object. Dropping it (closing the last handle) kills every process still in the job.
pub struct KillOnCloseJob(HANDLE);

// SAFETY: the handle is only passed to thread-safe Win32 calls.
unsafe impl Send for KillOnCloseJob {}
unsafe impl Sync for KillOnCloseJob {}

impl KillOnCloseJob {
    pub fn new() -> io::Result<Self> {
        let handle = unsafe { CreateJobObjectW(std::ptr::null(), std::ptr::null()) };
        if handle.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = Self(handle); // from here a failure closes the handle through Drop
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { mem::zeroed() };
        // BREAKAWAY_OK: a process the app starts later with CREATE_BREAKAWAY_FROM_JOB (a browser, KiCad for the planned
        // link) is not tied to the app's lifetime. Everything else, the engine included, still dies with the job.
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_BREAKAWAY_OK;
        let ok = unsafe {
            SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const _,
                mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if ok == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(job)
    }

    /// Adds a process (a handle with PROCESS_SET_QUOTA | PROCESS_TERMINATE rights) to the job.
    pub fn assign(&self, process: HANDLE) -> io::Result<()> {
        if unsafe { AssignProcessToJobObject(self.0, process) } == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    /// A job holding the current process, so every process it starts afterwards belongs to the job too.
    pub fn for_current_process() -> io::Result<Self> {
        let job = Self::new()?;
        job.assign(unsafe { GetCurrentProcess() })?;
        Ok(job)
    }
}

impl Drop for KillOnCloseJob {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.0) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;
        use std::os::windows::io::AsRawHandle;
    use std::os::windows::process::CommandExt;
    use std::process::{Child, Command, Stdio};
    use std::time::Duration;
    use windows_sys::Win32::Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT};
    use windows_sys::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Process32First, Process32Next, PROCESSENTRY32, TH32CS_SNAPPROCESS,
    };
    use windows_sys::Win32::System::Threading::{OpenProcess, WaitForSingleObject, PROCESS_SYNCHRONIZE};

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    const CREATE_BREAKAWAY_FROM_JOB: u32 = 0x0100_0000;
    /// Set in the helper process: what it does after joining its own job.
    const HELPER_ENV: &str = "COPPEREM_JOB_TEST_HELPER";

    /// Children of `parent` whose image name is `exe` (case-insensitive). A console child may have a `conhost.exe` sibling.
    fn children_named(parent: u32, exe: &str) -> Vec<u32> {
        let mut found = Vec::new();
        unsafe {
            let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            let mut e: PROCESSENTRY32 = mem::zeroed();
            e.dwSize = mem::size_of::<PROCESSENTRY32>() as u32;
            let mut more = Process32First(snap, &mut e) != 0;
            while more {
                let len = e.szExeFile.iter().position(|&c| c == 0).unwrap_or(e.szExeFile.len());
                let name: Vec<u8> = e.szExeFile[..len].iter().map(|&c| c as u8).collect();
                if e.th32ParentProcessID == parent && String::from_utf8_lossy(&name).eq_ignore_ascii_case(exe) {
                    found.push(e.th32ProcessID);
                }
                more = Process32Next(snap, &mut e) != 0;
            }
            CloseHandle(snap);
        }
        found
    }

    /// A handle that can be waited on. Waiting on the process is the check: an exit code of 0 proves nothing, since a
    /// process closed by the job may report any code.
    struct Watch(HANDLE);
    impl Watch {
        fn open(pid: u32) -> Watch {
            let h = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, pid) };
            assert!(!h.is_null(), "open process {pid}: {}", io::Error::last_os_error());
            Watch(h)
        }
        fn exits_within(&self, d: Duration) -> bool {
            unsafe { WaitForSingleObject(self.0, d.as_millis() as u32) == WAIT_OBJECT_0 }
        }
        fn running(&self) -> bool {
            unsafe { WaitForSingleObject(self.0, 0) == WAIT_TIMEOUT }
        }
    }
    impl Drop for Watch {
        fn drop(&mut self) { unsafe { CloseHandle(self.0) }; }
    }

    /// Ends the helper if a failed assertion leaves it running (it never signals one that has already ended).
    struct Reap(Child);
    impl Drop for Reap {
        fn drop(&mut self) {
            if let Ok(None) = self.0.try_wait() { let _ = self.0.kill(); }
            let _ = self.0.wait();
        }
    }

    /// Ends a process that is still running (it never signals one that has already ended: it waits on it first).
    struct EndWhenDropped(u32);
    impl Drop for EndWhenDropped {
        fn drop(&mut self) {
            use windows_sys::Win32::System::Threading::{OpenProcess, TerminateProcess, PROCESS_SYNCHRONIZE, PROCESS_TERMINATE};
            let h = unsafe { OpenProcess(PROCESS_TERMINATE | PROCESS_SYNCHRONIZE, 0, self.0) };
            if h.is_null() { return }
            if unsafe { WaitForSingleObject(h, 0) } == WAIT_TIMEOUT { unsafe { TerminateProcess(h, 1) }; }
            unsafe { CloseHandle(h) };
        }
    }

    fn ping(seconds: u32) -> Command {
        let mut c = Command::new("ping");
        c.args(["-n", &(seconds + 1).to_string(), "127.0.0.1"]).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
        c
    }

    #[test]
    fn dropping_the_job_kills_a_child_and_its_grandchild() {
        // cmd (the child) waits ~2 s, which is long enough to join the job, and then starts ping (the grandchild).
        let mut child = Command::new("cmd")
            .args(["/C", "ping -n 3 127.0.0.1 >nul & ping -n 60 127.0.0.1 >nul"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .creation_flags(CREATE_NO_WINDOW)
            .spawn()
            .expect("spawn cmd");
        let job = KillOnCloseJob::new().expect("create the job");
        job.assign(child.as_raw_handle() as HANDLE).expect("assign the child");

        // After 4 s the first ping is over and the long one runs: cmd has exactly one PING.EXE child (there may also be a
        // conhost.exe), started by a member of the job and so a member itself.
        std::thread::sleep(Duration::from_secs(4));
        let pings = children_named(child.id(), "PING.EXE");
        assert_eq!(pings.len(), 1, "exactly one ping grandchild: {pings:?}");
        let grandchild = Watch::open(pings[0]);
        assert!(grandchild.running(), "the grandchild runs before the job closes");
        assert!(child.try_wait().unwrap().is_none(), "the child runs before the job closes");

        drop(job);

        assert!(grandchild.exits_within(Duration::from_secs(10)), "the grandchild is gone after the job is dropped");
        let _ = child.wait().expect("the child is gone");
    }

    /// Not a test of its own: the body of the helper process that the crash tests start (this test executable, run again
    /// with HELPER_ENV set). It joins a job through the production path, starts a ping, reports its pid and waits to be killed.
    #[test]
    fn job_helper_process() {
        let Ok(mode) = std::env::var(HELPER_ENV) else { return };
        let _job = KillOnCloseJob::for_current_process().expect("the helper joins its own job");
        let mut cmd = ping(60);
        if mode == "breakaway" {
            cmd.creation_flags(CREATE_BREAKAWAY_FROM_JOB);
        }
        let grandchild = cmd.spawn().expect("the helper starts ping");
        println!("{}{}", crate::helper_line::MARKER, grandchild.id());
        std::thread::sleep(Duration::from_secs(120)); // only the test's TerminateProcess ends this earlier
    }

    /// Starts the helper in `mode` and returns it with the pid it reported.
    fn start_helper(mode: &str) -> (Reap, u32) {
        let mut helper = Command::new(std::env::current_exe().unwrap())
            .args(["job::tests::job_helper_process", "--exact", "--nocapture", "--test-threads=1"])
            .env(HELPER_ENV, mode)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .expect("start the helper");
        let out = helper.stdout.take().unwrap();
        let mut reap = Reap(helper); // ended on any failure below and when the test ends
        let pid = match crate::helper_line::read_pid(out, Duration::from_secs(15)) {
            Ok(pid) => pid,
            Err(e) => {
                let _ = reap.0.kill(); // never reported: still running (or already ended, then kill is a no-op error)
                panic!("{e}");
            }
        };
        (reap, pid)
    }

    #[test]
    fn a_crashed_app_takes_its_grandchild_with_it() {
        let (mut helper, pid) = start_helper("child");
        let grandchild = Watch::open(pid);
        assert!(grandchild.running(), "the grandchild runs while the app lives");

        helper.0.kill().expect("TerminateProcess on the helper: the app crashes without running any shutdown code");
        let _ = helper.0.wait();

        assert!(grandchild.exits_within(Duration::from_secs(10)), "the OS closed the job and ended the grandchild");
    }

    #[test]
    fn a_process_started_with_breakaway_outlives_the_crashed_app() {
        let (mut helper, pid) = start_helper("breakaway");
        let _end_ping = EndWhenDropped(pid); // the ping outlives the helper by design: end it, whatever the outcome
        let grandchild = Watch::open(pid);
        assert!(grandchild.running());

        helper.0.kill().expect("TerminateProcess on the helper");
        let _ = helper.0.wait();

        assert!(!grandchild.exits_within(Duration::from_secs(3)), "a breakaway process is not part of the job");
    }
}
