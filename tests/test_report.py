"""Unit tests for boot report analysis and archive security."""
import tempfile
import zipfile
from pathlib import Path

import pytest

from dtb_doctor.report import (
    UnsafeArchiveError,
    extract_archive_safe,
    MAX_FILE_SIZE,
    MAX_TOTAL_SIZE,
    MAX_FILES,
)


class TestArchiveSecurity:
    """Test archive extraction security measures."""
    
    def test_rejects_path_traversal(self):
        """Should reject archives with path traversal attempts."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            # Create a zip with path traversal
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../../../etc/passwd", "malicious content")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Path traversal" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_rejects_absolute_paths(self):
        """Should reject archives with absolute paths."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("/etc/passwd", "malicious content")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Path traversal" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_extracts_valid_archive(self):
        """Should successfully extract valid archives."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("dmesg.txt", "test log content")
                zf.writestr("logcat.txt", "test logcat content")
            
            extracted = extract_archive_safe(zip_path)
            
            assert "dmesg.txt" in extracted
            assert "logcat.txt" in extracted
            assert extracted["dmesg.txt"] == b"test log content"
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_file_count(self):
        """Should enforce file count limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create MAX_FILES + 1 files
                for i in range(MAX_FILES + 1):
                    zf.writestr(f"file{i}.txt", f"content {i}")
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "Too many files" in str(exc_info.value)
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_file_size(self):
        """Should enforce per-file size limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create a file larger than MAX_FILE_SIZE
                large_content = b"x" * (MAX_FILE_SIZE + 1)
                zf.writestr("large.txt", large_content)
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "too large" in str(exc_info.value).lower()
        finally:
            zip_path.unlink(missing_ok=True)
    
    def test_limits_total_size(self):
        """Should enforce total archive size limit."""
        with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as f:
            zip_path = Path(f.name)
        
        try:
            with zipfile.ZipFile(zip_path, "w") as zf:
                # Create multiple files that exceed total size when combined
                # but are each under the per-file limit
                # MAX_FILE_SIZE=5MB, MAX_TOTAL_SIZE=50MB
                # Create 11 files of 5MB each = 55MB total (exceeds 50MB limit)
                file_size = MAX_FILE_SIZE - 1024  # Just under per-file limit
                for i in range(11):
                    zf.writestr(f"file{i}.txt", b"x" * file_size)
            
            with pytest.raises(UnsafeArchiveError) as exc_info:
                extract_archive_safe(zip_path)
            
            assert "total size" in str(exc_info.value).lower()
        finally:
            zip_path.unlink(missing_ok=True)


class TestTarArchiveSecurity:
    """Test tar archive extraction security."""
    
    def test_rejects_symlinks(self):
        """Should reject tar archives containing symlinks."""
        import tarfile
        
        with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as f:
            tar_path = Path(f.name)
        
        try:
            with tarfile.open(tar_path, "w") as tf:
                # Create a symlink
                info = tarfile.TarInfo(name="symlink")
                info.type = tarfile.SYMTYPE
                info.linkname = "/etc/passwd"
                tf.addfile(info)
            
            # Symlinks should be skipped or rejected
            extracted = extract_archive_safe(tar_path)
            # Should not contain the symlink
            assert "symlink" not in extracted
        finally:
            tar_path.unlink(missing_ok=True)
    
    def test_extracts_valid_tar(self):
        """Should successfully extract valid tar archives."""
        import tarfile
        import io
        
        with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as f:
            tar_path = Path(f.name)
        
        try:
            with tarfile.open(tar_path, "w") as tf:
                # Add a regular file
                data = b"test content"
                info = tarfile.TarInfo(name="test.txt")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            
            extracted = extract_archive_safe(tar_path)
            assert "test.txt" in extracted
            assert extracted["test.txt"] == data
        finally:
            tar_path.unlink(missing_ok=True)


def test_andr36oid_report_ignores_routine_logs_and_reads_kernel(tmp_path):
    from dtb_doctor.report import analyse_boot_report
    path = tmp_path / "report.zip"
    routine = [
        "12-05 18:37:45.745  1459  1499 I SystemServerTimingAsync: ssm.onUnlockedUser-0_com.android.server.soundtrigger_middleware.SoundTriggerMiddlewareService$Lifecycle",
        "12-05 18:37:07.068  1459  1493 I commit_sys_config_file: [display-state,7]",
        "12-05 18:37:31.195  1459  1493 I chatty  : uid=1000(system) android.display expire 4 lines",
        "12-05 18:37:09.962  1459  1459 I pm_critical_info: Adding duplicate shared id: 1000 name=org.andr36oid.usbmode",
        "12-05 18:37:34.209  1832  1832 V FODCircleViewImpl: *** register callback for com.android.systemui.statusbar.phone.StatusBar$5@849bede",
    ]
    wifi = "12-05 18:37:31.233   769   769 E android.hardware.wifi@1.0-service: No USB Wi-Fi adapter found, plug one in and turn Wi-Fi on again"
    audio = "12-05 18:38:25.845   820   820 W AudioFlinger: createTrack_l(): mismatch between requested flags (00000004) and output flags (00000002)"
    rndis = "12-05 18:40:00.000   100   200 E UsbDeviceManager: Failed to configure RNDIS gadget"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("logcat.txt", "\n".join(routine * 8 + [wifi, audio, rndis, rndis]))
        z.writestr("kernel.txt", "<3>[   10.0] dwc2 ff400000.usb: probe failed with error -22\n[   11.0] mmc0: new high speed SDHC card\n")
        z.writestr("logcat-previous-start.txt", rndis)
    result = analyse_boot_report(path)
    assert result["status"] == "ok"
    assert "kernel.txt" in result["files_analysed"]
    findings = result["findings"]
    assert len(findings) == 5
    assert all(f["line"] not in routine for f in findings)
    assert any(f["file"] == "kernel.txt" and f["severity"] == "error" for f in findings)
    assert any(f["category"] == "wireless" and f["severity"] == "info" for f in findings)
    assert any(f["category"] == "audio" and f["severity"] == "warning" for f in findings)
    assert any(f["line"] == rndis and f["occurrences"] == 2 and not f["previous_boot"] for f in findings)
    assert any(f["line"] == rndis and f["previous_boot"] for f in findings)
    assert "ls -l /sys/class/udc" in result["diagnostic_commands"]


def test_invalid_report_returns_error(tmp_path):
    from dtb_doctor.report import analyse_boot_report
    path = tmp_path / "bad.zip"
    path.write_bytes(b"not a zip")
    assert analyse_boot_report(path)["status"] == "error"


def test_probe_defer_is_not_a_confirmed_failure():
    from dtb_doctor.report import analyse_dmesg
    result = analyse_dmesg("<3>[1.0] dwc2: probe failed with error -517")
    assert result[0]["severity"] == "info"
    assert result[0]["finding_type"] == "configuration_observation"


def test_report_classifies_policy_and_userspace_separately(tmp_path):
    from dtb_doctor.report import analyse_boot_report
    path = tmp_path / "report.zip"
    lines = [
        "[ 16.737540] fsck.f2fs: Info: No error was reported",
        "[ 24.083955] init: Command 'write /sys/fs/f2fs/data/cp_interval 200' action=boot took 0ms and failed: property 'dev.mnt.blk.data' doesn't exist",
        "[ 24.806719] init: Command 'stop vendor.audio-hal-4-0-msd' action=boot took 0ms and failed: service vendor.audio-hal-4-0-msd not found",
        "[ 25.706914] init: Command 'start vendor.audio-hal-4-0-msd' action=boot took 0ms and failed: service vendor.audio-hal-4-0-msd not found",
        '[ 42.349336] audit: avc: denied { open } for pid=238 path="/sys/class/usb/wakeup" scontext=u:r:system_suspend:s0 tcontext=u:object_r:sysfs:s0 tclass=dir permissive=1',
        '[ 56.349336] audit: avc: denied { open } for pid=240 path="/sys/class/usb/wakeup" scontext=u:r:system_suspend:s0 tcontext=u:object_r:sysfs:s0 tclass=dir permissive=1',
        '[ 57.349336] audit: avc: denied { open } for pid=240 path="/sys/class/usb/wakeup" scontext=u:r:system_suspend:s0 tcontext=u:object_r:sysfs:s0 tclass=dir permissive=0',
    ]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("kernel.txt", "\n".join(lines))
    result = analyse_boot_report(path, symptom="usb")
    findings = result["findings"]
    assert len(findings) == 4
    assert not any("No error was reported" in f["line"] for f in findings)
    assert not any(f["category"] in ("usb", "audio", "storage") for f in findings)
    audit = next(f for f in findings if f["finding_type"] == "policy_audit")
    assert audit["severity"] == "info"
    assert audit["occurrences"] == 2
    assert any(f["finding_type"] == "policy_denial" and f["severity"] == "warning" for f in findings)
    assert any(f["category"] == "android_init" and f["occurrences"] == 2 for f in findings)
    assert "ls -l /sys/class/udc" in result["diagnostic_commands"]


def test_report_recognises_kernel_oops():
    from dtb_doctor.report import analyse_dmesg
    result = analyse_dmesg("[ 12.0] BUG: unable to handle kernel paging request")
    assert result[0]["severity"] == "critical"


def test_report_audit_summary_counts_uncapped_records(tmp_path):
    from dtb_doctor.report import analyse_boot_report
    path = tmp_path / "audit.zip"
    logs = [
        f'[ 1.0] audit: avc: denied {{ open }} path="/sys/class/usb/file{i}" scontext=u:r:init:s0 tcontext=u:object_r:sysfs:s0 tclass=file permissive=1'
        for i in range(25)
    ]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("kernel.txt", "\n".join(logs + logs))
    result = analyse_boot_report(path, symptom="usb")
    assert result["summary"]["selinux"]["policy_audits"] == 50
    assert result["summary"]["selinux"]["unique"] == 25
    assert result["symptom_faults"] == 0
    assert result["omitted_findings"] == 10
    expanded = analyse_boot_report(path, symptom="usb", all_findings=True)
    assert len(expanded["findings"]) == 25
    assert expanded["omitted_findings"] == 0


def test_report_cli_hides_permissive_audits_by_default(tmp_path, capsys):
    from dtb_doctor.cli import main
    path = tmp_path / "audit.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("kernel.txt", '[ 1.0] audit: avc: denied { open } path="/sys/class/usb/test" permissive=1')
    main(["report", str(path), "--symptom", "usb"])
    output = capsys.readouterr().out
    assert "1 permissive audit records summarised" in output
    assert "USB: 0 direct warning/error findings" in output
    assert 'path="/sys/class/usb/test"' not in output
    main(["report", str(path), "--verbose"])
    assert 'path="/sys/class/usb/test"' in capsys.readouterr().out
