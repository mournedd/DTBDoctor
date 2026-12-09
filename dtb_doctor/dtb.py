"""Pure-Python Device Tree Blob (DTB) parser with dtc wrapper."""
from __future__ import annotations

import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

FDT_MAGIC = 0xD00D_FEED
FDT_BEGIN_NODE = 0x00000001
FDT_END_NODE = 0x00000002
FDT_PROP = 0x00000003
FDT_NOP = 0x00000004
FDT_END = 0x00000009


class DTBError(Exception):
    pass


class DTBFormatError(DTBError):
    pass


class DTCError(DTBError):
    pass


@dataclass
class FDTProperty:
    name: str
    value: bytes

    def as_strings(self) -> list[str]:
        if not self.value:
            return []
        return [s.decode("utf-8", errors="replace") for s in self.value.split(b"\0") if s]

    def as_string(self) -> str:
        s = self.value.split(b"\0")[0]
        return s.decode("utf-8", errors="replace")

    def as_u32(self) -> int:
        if len(self.value) != 4:
            raise ValueError(f"Expected 4 bytes for u32, got {len(self.value)}")
        return struct.unpack(">I", self.value)[0]

    def as_u32_list(self) -> list[int]:
        if len(self.value) % 4 != 0:
            raise ValueError(f"u32 list length not multiple of 4: {len(self.value)}")
        fmt = ">" + "I" * (len(self.value) // 4)
        return list(struct.unpack(fmt, self.value))

    def as_u64(self) -> int:
        if len(self.value) != 8:
            raise ValueError(f"Expected 8 bytes for u64, got {len(self.value)}")
        return struct.unpack(">Q", self.value)[0]

    def as_u64_list(self) -> list[int]:
        if len(self.value) % 8 != 0:
            raise ValueError(f"u64 list length not multiple of 8: {len(self.value)}")
        fmt = ">" + "Q" * (len(self.value) // 8)
        return list(struct.unpack(fmt, self.value))

    def as_phandle(self) -> int:
        return self.as_u32()

    def as_bytestring(self) -> str:
        return self.value.hex()

    def is_empty(self) -> bool:
        return len(self.value) == 0

    def __repr__(self) -> str:
        if not self.value:
            return f"<FDTProperty {self.name} (empty)>"
        try:
            s = self.as_string()
            if all(32 <= ord(c) < 127 or c == "\n" for c in s):
                return f"<FDTProperty {self.name}='{s}'>"
        except Exception:
            pass
        if len(self.value) <= 32:
            return f"<FDTProperty {self.name}=[{self.value.hex()}]>"
        return f"<FDTProperty {self.name} len={len(self.value)}>"


@dataclass
class FDTNode:
    name: str
    properties: dict[str, FDTProperty] = field(default_factory=dict)
    children: dict[str, "FDTNode"] = field(default_factory=dict)
    _parent: Optional["FDTNode"] = field(default=None, repr=False)

    def get_prop(self, name: str) -> Optional[FDTProperty]:
        return self.properties.get(name)

    def get_string(self, name: str) -> Optional[str]:
        p = self.properties.get(name)
        if p is None:
            return None
        try:
            return p.as_string()
        except Exception:
            return None

    def get_strings(self, name: str) -> Optional[list[str]]:
        p = self.properties.get(name)
        if p is None:
            return None
        try:
            return p.as_strings()
        except Exception:
            return None

    def get_u32(self, name: str) -> Optional[int]:
        p = self.properties.get(name)
        if p is None:
            return None
        try:
            return p.as_u32()
        except Exception:
            return None

    def get_u32_list(self, name: str) -> Optional[list[int]]:
        p = self.properties.get(name)
        if p is None:
            return None
        try:
            return p.as_u32_list()
        except Exception:
            return None

    def path(self) -> str:
        parts = []
        node = self
        while node is not None and node.name:
            parts.append(node.name)
            node = node._parent
        return "/" + "/".join(reversed(parts))

    def walk(self):
        yield self.path(), self
        for child in self.children.values():
            yield from child.walk()

    def find(self, pattern: str) -> list["FDTNode"]:
        results = []
        for path, node in self.walk():
            if path == pattern or path.endswith("/" + pattern) or (pattern.startswith("/") and path == pattern):
                results.append(node)
        return results

    def find_by_compatible(self, compatible: str) -> list["FDTNode"]:
        results = []
        for _path, node in self.walk():
            comps = node.get_strings("compatible")
            if comps and compatible in comps:
                results.append(node)
        return results

    def __repr__(self) -> str:
        return f"<FDTNode {self.name} props={list(self.properties)} children={list(self.children)}>"


@dataclass
class FDT:
    root: FDTNode
    mem_reserve_map: list[tuple[int, int]]
    boot_cpuid_phys: int
    version: int
    last_comp_version: int

    @staticmethod
    def parse(data: bytes) -> "FDT":
        """Parse a DTB binary with comprehensive validation.
        
        Validates:
        - Total size and header offsets
        - Block boundaries and alignment
        - Property name offsets
        - Node nesting and termination
        - Mandatory FDT_END token
        """
        if len(data) < 40:
            raise DTBFormatError("Data too short for DTB header (minimum 40 bytes)")
        
        magic, totalsize, off_dt_struct, off_dt_strings, off_mem_rsvmap, version, last_comp_version, boot_cpuid_phys = struct.unpack(">8I", data[:32])
        
        if magic != FDT_MAGIC:
            raise DTBFormatError(f"Bad DTB magic: 0x{magic:08x} (expected 0x{FDT_MAGIC:08x})")
        
        # Validate totalsize
        if totalsize > len(data):
            raise DTBFormatError(f"Declared totalsize ({totalsize}) exceeds actual data size ({len(data)})")
        if totalsize < 40:
            raise DTBFormatError(f"Invalid totalsize: {totalsize}")
        
        # Validate version
        if version < 17:
            if version != 16 or off_dt_strings < off_dt_struct:
                raise DTBFormatError("Unsupported legacy DTB layout")
            size_dt_strings = struct.unpack(">I", data[32:36])[0]
            size_dt_struct = off_dt_strings - off_dt_struct
        else:
            if len(data) < 40:
                raise DTBFormatError("Data too short for version 17+ header")
            size_dt_strings, size_dt_struct = struct.unpack(">2I", data[32:40])
        
        # Validate offsets and sizes
        if not 40 <= off_mem_rsvmap < totalsize or off_mem_rsvmap % 8 != 0:
            raise DTBFormatError(f"Invalid memory reserve map offset: {off_mem_rsvmap}")
        if not 40 <= off_dt_struct < totalsize or off_dt_struct % 4 != 0:
            raise DTBFormatError(f"Invalid struct offset: {off_dt_struct}")
        if not 40 <= off_dt_strings <= totalsize or (off_dt_strings == totalsize and size_dt_strings != 0):
            raise DTBFormatError(f"Invalid strings offset: {off_dt_strings}")
        if off_dt_strings + size_dt_strings > totalsize:
            raise DTBFormatError(f"Strings block extends beyond totalsize")
        if off_dt_struct + size_dt_struct > totalsize:
            raise DTBFormatError(f"Struct block extends beyond totalsize")

        struct_limit = off_dt_struct + size_dt_struct
        strings_limit = off_dt_strings + size_dt_strings
        if size_dt_strings and off_dt_struct < strings_limit and off_dt_strings < struct_limit:
            raise DTBFormatError("Overlapping structure and strings blocks")
        if off_dt_struct <= off_mem_rsvmap < struct_limit or off_dt_strings <= off_mem_rsvmap < strings_limit:
            raise DTBFormatError("Memory reserve map overlaps another block")
        reserve_limit = min([totalsize] + [offset for offset in (off_dt_struct, off_dt_strings)
                                           if offset > off_mem_rsvmap])
        mem_reserve_map = []
        pos = off_mem_rsvmap
        while True:
            if pos + 16 > reserve_limit:
                raise DTBFormatError("Memory reserve map overrun")
            addr, size = struct.unpack(">2Q", data[pos:pos + 16])
            pos += 16
            if addr == 0 and size == 0:
                break
            mem_reserve_map.append((addr, size))

        strings_end = off_dt_strings + size_dt_strings
        strings = data[off_dt_strings:strings_end]

        def get_string(off: int) -> str:
            if off < 0 or off >= len(strings):
                raise DTBFormatError(f"Property name offset {off} out of bounds")
            end = strings.find(b"\0", off)
            if end == -1 or end == off:
                raise DTBFormatError("Invalid or unterminated property name")
            try:
                return strings[off:end].decode("ascii")
            except UnicodeDecodeError as exc:
                raise DTBFormatError("Invalid property name encoding") from exc

        struct_end = off_dt_struct + size_dt_struct
        tokens = data[off_dt_struct:struct_end]

        stack: list[FDTNode] = []
        root: Optional[FDTNode] = None
        i = 0
        max_depth = 64  # Prevent stack overflow from deeply nested nodes
        found_end = False
        
        while i < len(tokens):
            if i + 4 > len(tokens):
                raise DTBFormatError("Truncated token at end of struct block")
            
            token = struct.unpack(">I", tokens[i:i + 4])[0]
            i += 4
            
            if token == FDT_BEGIN_NODE:
                if len(stack) >= max_depth:
                    raise DTBFormatError(f"Node nesting depth exceeds maximum ({max_depth})")
                
                end = tokens.find(b"\0", i)
                if end == -1:
                    raise DTBFormatError("Unterminated node name")
                try:
                    name = tokens[i:end].decode("ascii")
                except UnicodeDecodeError as exc:
                    raise DTBFormatError("Invalid node name encoding") from exc
                length = end - i + 1
                i += (length + 3) & ~3  # Align to 4 bytes
                
                node = FDTNode(name=name)
                if stack:
                    if not name or "/" in name or name in stack[-1].children:
                        raise DTBFormatError(f"Invalid or duplicate node name: {name}")
                    node._parent = stack[-1]
                    stack[-1].children[name] = node
                else:
                    if root is not None or name:
                        raise DTBFormatError("Invalid or duplicate root node")
                    root = node
                stack.append(node)
                
            elif token == FDT_END_NODE:
                if not stack:
                    raise DTBFormatError("Unexpected END_NODE without matching BEGIN_NODE")
                stack.pop()
                
            elif token == FDT_PROP:
                if len(tokens) < i + 8:
                    raise DTBFormatError("Truncated property header")
                prop_len, nameoff = struct.unpack(">2I", tokens[i:i + 8])
                i += 8
                
                if prop_len > size_dt_struct:  # Sanity check
                    raise DTBFormatError(f"Property length {prop_len} exceeds struct block size")
                if len(tokens) < i + prop_len:
                    raise DTBFormatError("Truncated property value")
                
                prop_value = tokens[i:i + prop_len]
                i += prop_len
                if prop_len % 4:
                    i += 4 - (prop_len % 4)  # Align to 4 bytes
                
                prop_name = get_string(nameoff)
                if not stack:
                    raise DTBFormatError("Property found outside of node")
                if prop_name in stack[-1].properties:
                    raise DTBFormatError(f"Duplicate property: {prop_name}")
                stack[-1].properties[prop_name] = FDTProperty(name=prop_name, value=prop_value)
                    
            elif token == FDT_NOP:
                continue
                
            elif token == FDT_END:
                found_end = True
                break
                
            else:
                raise DTBFormatError(f"Unknown token 0x{token:08x} at offset {i - 4}")
        
        if not found_end:
            raise DTBFormatError("Missing FDT_END token")
        if stack:
            raise DTBFormatError(f"Unclosed nodes at end of DTB ({len(stack)} nodes still open)")

        if root is None:
            raise DTBFormatError("No root node found")

        return FDT(
            root=root,
            mem_reserve_map=mem_reserve_map,
            boot_cpuid_phys=boot_cpuid_phys,
            version=version,
            last_comp_version=last_comp_version,
        )

    @classmethod
    def from_file(cls, path: str | Path) -> "FDT":
        """Parse a DTB file, or compile DTS to DTB first if needed."""
        path = Path(path)
        
        # Check if it's a DTS file (text format)
        suffix = path.suffix.lower()
        if suffix == ".dts":
            # Compile DTS to DTB using DTC wrapper
            if not DTC.available():
                raise DTCError("dtc is required to compile DTS files")
            dtb_data = DTC.compile(path)
            return cls.parse(dtb_data)
        elif suffix == ".dtbo":
            # DTBO files are also binary DTB format
            data = path.read_bytes()
            return cls.parse(data)
        else:
            # Assume binary DTB
            data = path.read_bytes()
            return cls.parse(data)

    def resolve_phandles(self) -> dict[int, FDTNode]:
        phandle_map: dict[int, FDTNode] = {}
        for _path, node in self.root.walk():
            ph = node.get_u32("phandle")
            if ph is not None:
                phandle_map[ph] = node
            lph = node.get_u32("linux,phandle")
            if lph is not None:
                phandle_map[lph] = node
        return phandle_map

    def resolve_alias(self, alias: str) -> Optional[FDTNode]:
        aliases = self.root.children.get("aliases")
        if aliases is None:
            return None
        prop = aliases.properties.get(alias)
        if prop is None:
            return None
        path = prop.as_string()
        if not path.startswith("/"):
            return None
        parts = [p for p in path.split("/") if p]
        node = self.root
        for part in parts:
            node = node.children.get(part)
            if node is None:
                return None
        return node

    def compatible_list(self) -> list[str]:
        comps = self.root.get_strings("compatible")
        return comps or []

    def model(self) -> Optional[str]:
        return self.root.get_string("model")

    def get_all_nodes(self) -> list[tuple[str, FDTNode]]:
        return list(self.root.walk())

    def get_panels(self) -> list[FDTNode]:
        panels = []
        for _path, node in self.root.walk():
            comps = node.get_strings("compatible")
            if comps:
                for c in comps:
                    if "panel" in c.lower() or "dsi" in c.lower() or "lcd" in c.lower():
                        panels.append(node)
                        break
        return panels

    def get_audio_nodes(self) -> list[FDTNode]:
        results = []
        for _path, node in self.root.walk():
            comps = node.get_strings("compatible")
            if comps:
                for c in comps:
                    if any(x in c.lower() for x in ("audio", "codec", "sound", "es8156", "es7243", "amplifier", "amp")):
                        results.append(node)
                        break
            if node.name == "sound" or node.name.startswith("audio") or "-sound" in node.name:
                results.append(node)
        return results

    def get_usb_nodes(self) -> list[FDTNode]:
        results = []
        for _path, node in self.root.walk():
            comps = node.get_strings("compatible")
            if comps:
                for c in comps:
                    if "usb" in c.lower() or "dwc3" in c.lower() or "ehci" in c.lower() or "ohci" in c.lower():
                        results.append(node)
                        break
        return results

    def get_regulator_nodes(self) -> list[FDTNode]:
        results = []
        for _path, node in self.root.walk():
            if "regulator" in node.name:
                results.append(node)
            comps = node.get_strings("compatible")
            if comps:
                for c in comps:
                    if "regulator" in c.lower():
                        results.append(node)
                        break
        return results

    def get_gpio_nodes(self) -> list[FDTNode]:
        results = []
        for _path, node in self.root.walk():
            comps = node.get_strings("compatible")
            if comps:
                for c in comps:
                    if "gpio" in c.lower():
                        results.append(node)
                        break
        return results

    def to_dict(self) -> dict[str, Any]:
        def node_dict(n: FDTNode) -> dict[str, Any]:
            d: dict[str, Any] = {"_properties": {}}
            for k, p in n.properties.items():
                val: Any
                try:
                    val = p.as_strings()
                except Exception:
                    try:
                        val = p.as_u32_list()
                    except Exception:
                        val = p.value.hex()
                d["_properties"][k] = val
            for k, c in n.children.items():
                d[k] = node_dict(c)
            return d
        return node_dict(self.root)


class DTC:
    DTC_BIN = "dtc"

    @classmethod
    def available(cls) -> bool:
        return bool(
            Path("/usr/bin/dtc").exists()
            or Path("/usr/local/bin/dtc").exists()
            or subprocess.run(["which", cls.DTC_BIN], capture_output=True, timeout=5).returncode == 0
        )

    @classmethod
    def decompile(cls, dtb_path: str | Path, dts_path: Optional[str | Path] = None, timeout: int = 30) -> str:
        if not cls.available():
            raise DTCError("dtc is not installed")
        dtb_path = Path(dtb_path)
        args = [cls.DTC_BIN, "-I", "dtb", "-O", "dts", "-o", "-", str(dtb_path)]
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            raise DTCError(f"dtc decompile failed: {result.stderr}")
        if dts_path is not None:
            Path(dts_path).write_text(result.stdout, encoding="utf-8")
        return result.stdout

    @classmethod
    def compile(cls, dts_path: str | Path, dtb_path: Optional[str | Path] = None, dtsi_paths: Optional[list[str | Path]] = None, timeout: int = 30) -> bytes:
        if not cls.available():
            raise DTCError("dtc is not installed")
        dts_path = Path(dts_path)
        args = [cls.DTC_BIN, "-I", "dts", "-O", "dtb", str(dts_path), "-o", "-"]
        if dtsi_paths:
            for p in dtsi_paths:
                args += ["-i", str(Path(p).parent)]
        result = subprocess.run(args, capture_output=True, timeout=timeout)
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", errors="replace")
            raise DTCError(f"dtc compile failed: {stderr}")
        if dtb_path is not None:
            Path(dtb_path).write_bytes(result.stdout)
        return result.stdout

    @classmethod
    def validate(cls, dtb_path: str | Path, timeout: int = 30) -> bool:
        if not cls.available():
            raise DTCError("dtc is not installed")
        args = [cls.DTC_BIN, "-I", "dtb", str(dtb_path)]
        result = subprocess.run(args, capture_output=True, timeout=timeout)
        return result.returncode == 0
