from pathlib import Path


def is_tmpfs(dir_fd: int) -> bool:
    try:
        fdinfo = Path(f"/proc/self/fdinfo/{dir_fd}").read_text(encoding="ascii")
        ids = [line.split()[1] for line in fdinfo.splitlines()
               if line.startswith("mnt_id:") and len(line.split()) == 2]
        if len(ids) != 1 or not ids[0].isdigit():
            return False
        mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    candidates: list[str] = []
    for line in mountinfo.splitlines():
        head, sep, tail = line.partition(" - ")
        fields, fs = head.split(), tail.split()
        if sep and fields and fields[0] == ids[0] and fs:
            candidates.append(fs[0])
    return candidates == ["tmpfs"]
