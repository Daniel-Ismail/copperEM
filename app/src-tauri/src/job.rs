//! Windows: a Job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` that owns the app's process tree (R53c).
//!
//! A PyInstaller one-file engine is a bootloader plus the real engine as its child. If the app dies without running its
//! shutdown code (crash, task manager, power-off of the session), nothing would signal them and the engine would be
//! orphaned. A job whose last handle is the app's own closes when the app process ends, and Windows then terminates
//! every process still in it.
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
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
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
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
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
    use std::process::{Command, Stdio};
    use std::time::Duration;
    use windows_sys::Win32::Foundation::{WAIT_OBJECT_0, WAIT_TIMEOUT};
    use windows_sys::Win32::System::Diagnostics::ToolHelp::{
        CreateToolhelp32Snapshot, Process32First, Process32Next, PROCESSENTRY32, TH32CS_SNAPPROCESS,
    };
    use windows_sys::Win32::System::Threading::{OpenProcess, WaitForSingleObject, PROCESS_SYNCHRONIZE};

    const CREATE_NO_WINDOW: u32 = 0x0800_0000;

    fn children_of(parent: u32) -> Vec<u32> {
        let mut found = Vec::new();
        unsafe {
            let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            let mut e: PROCESSENTRY32 = mem::zeroed();
            e.dwSize = mem::size_of::<PROCESSENTRY32>() as u32;
            let mut more = Process32First(snap, &mut e) != 0;
            while more {
                if e.th32ParentProcessID == parent {
                    found.push(e.th32ProcessID);
                }
                more = Process32Next(snap, &mut e) != 0;
            }
            CloseHandle(snap);
        }
        found
    }

    fn exited(h: HANDLE, within: Duration) -> bool {
        unsafe { WaitForSingleObject(h, within.as_millis() as u32) == WAIT_OBJECT_0 }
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

        // The short ping ends after ~2 s and the long one starts then: after 4 s the child has exactly one child, which
        // was started by a member of the job and so belongs to it.
        std::thread::sleep(Duration::from_secs(4));
        let grandchild = *children_of(child.id()).first().expect("the grandchild is running");
        let g = unsafe { OpenProcess(PROCESS_SYNCHRONIZE, 0, grandchild) };
        assert!(!g.is_null(), "open the grandchild");
        assert_eq!(unsafe { WaitForSingleObject(g, 0) }, WAIT_TIMEOUT, "the grandchild runs before the job closes");
        assert!(child.try_wait().unwrap().is_none(), "the child runs before the job closes");

        drop(job);

        assert!(exited(g, Duration::from_secs(10)), "the grandchild is gone after the job is dropped");
        let status = child.wait().expect("the child is gone");
        assert!(!status.success());
        unsafe { CloseHandle(g) };
    }
}
