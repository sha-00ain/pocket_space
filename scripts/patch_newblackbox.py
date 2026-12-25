#!/usr/bin/env python3
"""Patch ALEX5402/NewBlackbox native JNI code for Android 13+ ART compatibility.

Fixes the SIGABRT CheckJNI crash inside NativeCore.init(int) where Bcore calls
Field.getArtField()J without checking/clearing the resulting NoSuchMethodError
on Android 13+ ART. Also applies the same safe exception handling and field
fallback for Method/Executable.getArtMethod()J if present.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple


CPP_EXTS = {".cpp", ".cc", ".cxx"}
HEADER_EXTS = {".h", ".hpp", ".hh"}
ALL_EXTS = CPP_EXTS | HEADER_EXTS | {".c"}

# Map missing reflection methods to ordered (field_name, field_sig, getter) fallbacks.
TARGET_METHODS = {
    "getArtField": [
        ("artField", "J", "GetLongField", "jlong"),
        ("artField", "I", "GetIntField", "jint"),
    ],
    "getArtMethod": [
        ("artMethod", "J", "GetLongField", "jlong"),
        ("artMethod", "I", "GetIntField", "jint"),
    ],
}

GENERIC_VAR_NAMES = {
    "mid",
    "m",
    "id",
    "method",
    "methodId",
    "method_id",
    "jmid",
    "fid",
    "fn",
}


def find_matching_paren(text: str, open_idx: int) -> int:
    """Return index of matching ')' for text[open_idx] == '(', or -1."""
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    break
                i += 1
        elif ch == "'":
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "'":
                    break
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def split_top_level_args(arg_str: str) -> List[str]:
    """Split C/C++ argument string on top-level commas."""
    args: List[str] = []
    start = 0
    depth_paren = 0
    depth_angle = 0
    depth_bracket = 0
    depth_brace = 0
    i = 0
    n = len(arg_str)
    while i < n:
        ch = arg_str[i]
        if ch == '"':
            i += 1
            while i < n:
                if text_at(arg_str, i) == "\\":
                    i += 2
                    continue
                if arg_str[i] == '"':
                    break
                i += 1
        elif ch == "'":
            i += 1
            while i < n:
                if text_at(arg_str, i) == "\\":
                    i += 2
                    continue
                if arg_str[i] == "'":
                    break
                i += 1
        elif ch == "/" and i + 1 < n and arg_str[i + 1] == "/":
            nl = arg_str.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        elif ch == "/" and i + 1 < n and arg_str[i + 1] == "*":
            end = arg_str.find("*/", i + 2)
            i = n if end == -1 else end + 1
        elif ch == "(":
            depth_paren += 1
        elif ch == ")":
            depth_paren = max(0, depth_paren - 1)
        elif ch == "[":
            depth_bracket += 1
        elif ch == "]":
            depth_bracket = max(0, depth_bracket - 1)
        elif ch == "{":
            depth_brace += 1
        elif ch == "}":
            depth_brace = max(0, depth_brace - 1)
        elif ch == "<":
            # Only treat '<' as template open when not likely a shift/compare inside parens
            depth_angle += 1
        elif ch == ">":
            if i > 0 and arg_str[i - 1] != "-":
                depth_angle = max(0, depth_angle - 1)
        elif ch == "," and depth_paren == 0 and depth_bracket == 0 and depth_brace == 0:
            args.append(arg_str[start:i].strip())
            start = i + 1
        i += 1
    tail = arg_str[start:].strip()
    if tail:
        args.append(tail)
    return args


def text_at(s: str, i: int) -> str:
    return s[i] if i < len(s) else ""


def is_in_comment_or_string(text: str, pos: int) -> bool:
    """Quick scan from line start to skip single-line // comments."""
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos]
    return "//" in prefix


def normalize_expr(expr: str) -> str:
    return re.sub(r"\s+", "", expr.strip())


def build_safe_get_method_id(env_expr: str, cls_expr: str, name_lit: str, sig_lit: str) -> str:
    return (
        f"[&]() -> jmethodID {{ "
        f"jmethodID _ps_mid = {env_expr}->GetMethodID({cls_expr}, {name_lit}, {sig_lit}); "
        f"if ({env_expr}->ExceptionCheck()) {{ {env_expr}->ExceptionClear(); _ps_mid = nullptr; }} "
        f"return _ps_mid; }}()"
    )


def build_safe_call_long_method(
    env_expr: str,
    obj_expr: str,
    mid_expr: str,
    method_name: str,
) -> str:
    fallbacks = TARGET_METHODS[method_name]
    fb_lines: List[str] = []
    for idx, (field_name, field_sig, getter, jtype) in enumerate(fallbacks):
        fid_var = f"_ps_fid_{idx}"
        val_var = f"_ps_fval_{idx}"
        fb_lines.append(
            f'jfieldID {fid_var} = {env_expr}->GetFieldID(_ps_cls, "{field_name}", "{field_sig}"); '
            f"if ({env_expr}->ExceptionCheck()) {{ {env_expr}->ExceptionClear(); {fid_var} = nullptr; }} "
            f"if ({fid_var} != nullptr) {{ "
            f"{jtype} {val_var} = {env_expr}->{getter}(_ps_obj, {fid_var}); "
            f"{env_expr}->DeleteLocalRef(_ps_cls); "
            f"if (!{env_expr}->ExceptionCheck()) return static_cast<jlong>({val_var}); "
            f"{env_expr}->ExceptionClear(); "
            f"return 0; }}"
        )
    fallback_block = " ".join(fb_lines)
    return (
        f"[&]() -> jlong {{ "
        f"jobject _ps_obj = ({obj_expr}); "
        f"jmethodID _ps_mid = ({mid_expr}); "
        f"if (_ps_mid != nullptr && _ps_obj != nullptr) {{ "
        f"jlong _ps_val = {env_expr}->CallLongMethod(_ps_obj, _ps_mid); "
        f"if (!{env_expr}->ExceptionCheck()) return _ps_val; "
        f"{env_expr}->ExceptionClear(); }} "
        f"if (_ps_obj != nullptr) {{ "
        f"jclass _ps_cls = {env_expr}->GetObjectClass(_ps_obj); "
        f"if ({env_expr}->ExceptionCheck()) {{ {env_expr}->ExceptionClear(); _ps_cls = nullptr; }} "
        f"if (_ps_cls != nullptr) {{ "
        f"{fallback_block} "
        f"{env_expr}->DeleteLocalRef(_ps_cls); }} }} "
        f"return 0; }}()"
    )


def extract_assigned_lhs(text: str, expr_start: int) -> Optional[str]:
    """Extract LHS identifier/member expression if `... = GetMethodID(...)` precedes expr_start."""
    prefix = text[max(0, expr_start - 160) : expr_start]
    m = re.search(r"([A-Za-z_]\w*(?:\s*(?:->|\.)\s*[A-Za-z_]\w*)*)\s*=\s*$", prefix)
    if not m:
        return None
    lhs = m.group(1).strip()
    if lhs in {"return", "if", "else", "while", "for"}:
        return None
    return lhs


def print_context(path: Path, text: str, needle: str, radius: int = 18) -> None:
    lines = text.splitlines()
    hits = [i for i, line in enumerate(lines) if needle in line]
    if not hits:
        return
    print(f"--- Context for '{needle}' in {path} ---")
    shown = set()
    for idx in hits:
        start = max(0, idx - radius)
        end = min(len(lines), idx + radius + 1)
        if any(i in shown for i in range(start, end)):
            start = max(start, max(shown) + 1)
        if start >= end:
            continue
        for ln in range(start, end):
            shown.add(ln)
            marker = ">>>" if ln == idx else "   "
            print(f"{marker} {ln + 1:4d}: {lines[ln]}")
        print("    ...")


def find_target_method_from_expr(expr: str) -> Optional[str]:
    lowered = expr.lower()
    if "getartfield" in lowered or "get_art_field" in lowered:
        return "getArtField"
    if "getartmethod" in lowered or "get_art_method" in lowered:
        return "getArtMethod"
    return None


def scan_for_vars(files: List[Path]) -> Tuple[dict, dict]:
    """Pass 1: find variables/members assigned from GetMethodID(..., 'getArtField'/'getArtMethod', '()J')."""
    global_vars: dict = {}
    file_vars: dict = {}

    pattern = re.compile(r"\b([A-Za-z_]\w*)\s*->\s*GetMethodID\s*\(")
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in pattern.finditer(text):
            if is_in_comment_or_string(text, m.start()):
                continue
            open_idx = m.end() - 1
            close_idx = find_matching_paren(text, open_idx)
            if close_idx == -1:
                continue
            args = split_top_level_args(text[open_idx + 1 : close_idx])
            if len(args) != 3:
                continue
            name_clean = args[1].strip().strip('"')
            if name_clean not in TARGET_METHODS:
                continue
            lhs = extract_assigned_lhs(text, m.start())
            if not lhs:
                continue
            norm = normalize_expr(lhs)
            file_vars.setdefault(str(path), {})[norm] = name_clean
            if norm not in GENERIC_VAR_NAMES and ("." in norm or "->" in norm or "art" in norm.lower()):
                global_vars[norm] = name_clean
    return global_vars, file_vars


def patch_nested_call_long_with_get_method_id(text: str, path: Path) -> Tuple[str, int]:
    """Patch env->CallLongMethod(obj, env->GetMethodID(cls, 'getArtField', '()J'))."""
    pattern = re.compile(r"\b([A-Za-z_]\w*)\s*->\s*CallLongMethod\s*\(")
    out = []
    pos = 0
    count = 0
    for m in pattern.finditer(text):
        if m.start() < pos:
            continue
        if is_in_comment_or_string(text, m.start()):
            continue
        open_idx = m.end() - 1
        close_idx = find_matching_paren(text, open_idx)
        if close_idx == -1:
            continue
        # Skip already patched snippets
        if "_ps_mid" in text[open_idx : close_idx]:
            continue
        args = split_top_level_args(text[open_idx + 1 : close_idx])
        if len(args) != 2:
            continue
        nested = re.match(
            r"^\s*([A-Za-z_]\w*)\s*->\s*GetMethodID\s*\((.*)\)\s*$",
            args[1],
            re.DOTALL,
        )
        if not nested:
            continue
        g_args = split_top_level_args(nested.group(2))
        if len(g_args) != 3:
            continue
        name_clean = g_args[1].strip().strip('"')
        sig_clean = g_args[2].strip().strip('"')
        if name_clean not in TARGET_METHODS or sig_clean != "()J":
            continue

        env_expr = m.group(1)
        safe_mid = build_safe_get_method_id(nested.group(1), g_args[0], g_args[1], g_args[2])
        replacement = build_safe_call_long_method(env_expr, args[0], safe_mid, name_clean)
        out.append(text[pos : m.start()])
        out.append(replacement)
        pos = close_idx + 1
        count += 1
        print(f"PATCHED nested CallLongMethod({name_clean}) in {path}")
    out.append(text[pos:])
    return "".join(out), count


def patch_standalone_get_method_id(text: str, path: Path) -> Tuple[str, int]:
    """Patch env->GetMethodID(cls, 'getArtField', '()J') so pending exception is cleared."""
    pattern = re.compile(r"\b([A-Za-z_]\w*)\s*->\s*GetMethodID\s*\(")
    out = []
    pos = 0
    count = 0
    for m in pattern.finditer(text):
        if m.start() < pos:
            continue
        if is_in_comment_or_string(text, m.start()):
            continue
        # Skip if already inside our lambda wrapper
        lookback = text[max(0, m.start() - 48) : m.start()]
        if "jmethodID _ps_mid =" in lookback:
            continue
        open_idx = m.end() - 1
        close_idx = find_matching_paren(text, open_idx)
        if close_idx == -1:
            continue
        args = split_top_level_args(text[open_idx + 1 : close_idx])
        if len(args) != 3:
            continue
        name_clean = args[1].strip().strip('"')
        if name_clean not in TARGET_METHODS:
            continue
        env_expr = m.group(1)
        replacement = build_safe_get_method_id(env_expr, args[0], args[1], args[2])
        out.append(text[pos : m.start()])
        out.append(replacement)
        pos = close_idx + 1
        count += 1
        print(f"PATCHED GetMethodID({name_clean}) in {path}")
    out.append(text[pos:])
    return "".join(out), count


def patch_call_long_method(
    text: str,
    path: Path,
    local_vars: dict,
    global_vars: dict,
) -> Tuple[str, int]:
    """Patch env->CallLongMethod(obj, mid) when mid holds getArtField or getArtMethod."""
    pattern = re.compile(r"\b([A-Za-z_]\w*)\s*->\s*CallLongMethod\s*\(")
    out = []
    pos = 0
    count = 0
    for m in pattern.finditer(text):
        if m.start() < pos:
            continue
        if is_in_comment_or_string(text, m.start()):
            continue
        lookback = text[max(0, m.start() - 48) : m.start()]
        if "jlong _ps_val =" in lookback:
            continue
        open_idx = m.end() - 1
        close_idx = find_matching_paren(text, open_idx)
        if close_idx == -1:
            continue
        args = split_top_level_args(text[open_idx + 1 : close_idx])
        if len(args) != 2:
            continue
        mid_norm = normalize_expr(args[1])
        method_name = (
            local_vars.get(mid_norm)
            or global_vars.get(mid_norm)
            or find_target_method_from_expr(args[1])
        )
        if not method_name:
            continue
        env_expr = m.group(1)
        replacement = build_safe_call_long_method(env_expr, args[0], args[1], method_name)
        out.append(text[pos : m.start()])
        out.append(replacement)
        pos = close_idx + 1
        count += 1
        print(f"PATCHED CallLongMethod({args[1].strip()} -> {method_name}) in {path}")
    out.append(text[pos:])
    return "".join(out), count


JAVA_SAFE_FIELD_HELPERS = {
    "pastSigningCertificates": (
        "_psReadPastSigningCerts",
        """
    private static android.content.pm.Signature[] _psReadPastSigningCerts(Object details) {
        if (details == null) {
            return null;
        }
        try {
            java.lang.reflect.Field f = details.getClass().getField("pastSigningCertificates");
            Object val = f.get(details);
            if (val instanceof android.content.pm.Signature[]) {
                return (android.content.pm.Signature[]) val;
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Field f = details.getClass().getDeclaredField("pastSigningCertificates");
            f.setAccessible(true);
            Object val = f.get(details);
            if (val instanceof android.content.pm.Signature[]) {
                return (android.content.pm.Signature[]) val;
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Method m = details.getClass().getMethod("getPastSigningCertificates");
            Object val = m.invoke(details);
            if (val instanceof android.content.pm.Signature[]) {
                return (android.content.pm.Signature[]) val;
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Field f = details.getClass().getDeclaredField("mPastSigningCertificates");
            f.setAccessible(true);
            Object val = f.get(details);
            if (val instanceof android.content.pm.Signature[]) {
                return (android.content.pm.Signature[]) val;
            }
        } catch (Throwable ignored) {
        }
        return null;
    }
""",
    ),
    "baseCodePath": (
        "_psReadBaseCodePath",
        """
    private static String _psReadBaseCodePath(Object pkg) {
        if (pkg == null) {
            return null;
        }
        try {
            java.lang.reflect.Field f = pkg.getClass().getField("baseCodePath");
            Object val = f.get(pkg);
            if (val instanceof String) {
                return (String) val;
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Field f = pkg.getClass().getDeclaredField("baseCodePath");
            f.setAccessible(true);
            Object val = f.get(pkg);
            if (val instanceof String) {
                return (String) val;
            }
        } catch (Throwable ignored) {
        }
        try {
            java.lang.reflect.Method m = pkg.getClass().getMethod("getBaseCodePath");
            Object val = m.invoke(pkg);
            if (val instanceof String) {
                return (String) val;
            }
        } catch (Throwable ignored) {
        }
        return null;
    }
""",
    ),
}


def find_top_level_class_open_brace(text: str) -> int:
    """Return index of '{' opening the top-level Java class declaration, or -1."""
    # Ignore comments/strings while scanning for top-level class declaration
    i = 0
    n = len(text)
    brace_depth = 0
    while i < n:
        ch = text[i]
        if ch == '"':
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == '"':
                    break
                i += 1
        elif ch == "'":
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == "'":
                    break
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            nl = text.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 1
        elif ch == "{":
            brace_depth += 1
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
        elif brace_depth == 0 and text.startswith("class", i):
            before = text[i - 1] if i > 0 else " "
            after = text[i + 5] if i + 5 < n else " "
            if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
                brace_idx = text.find("{", i + 5)
                return brace_idx
        i += 1
    return -1


def mask_java_comments_and_strings(text: str) -> str:
    """Return a same-length copy with comments and string/char literals replaced by spaces."""
    chars = list(text)
    i = 0
    n = len(chars)
    while i < n:
        ch = chars[i]
        if ch == '"':
            chars[i] = " "
            i += 1
            while i < n:
                if chars[i] == "\\":
                    chars[i] = " "
                    if i + 1 < n:
                        chars[i + 1] = " "
                    i += 2
                    continue
                end_quote = chars[i] == '"'
                chars[i] = " "
                i += 1
                if end_quote:
                    break
            continue
        if ch == "'":
            chars[i] = " "
            i += 1
            while i < n:
                if chars[i] == "\\":
                    chars[i] = " "
                    if i + 1 < n:
                        chars[i + 1] = " "
                    i += 2
                    continue
                end_quote = chars[i] == "'"
                chars[i] = " "
                i += 1
                if end_quote:
                    break
            continue
        if ch == "/" and i + 1 < n and chars[i + 1] == "/":
            while i < n and chars[i] != "\n":
                chars[i] = " "
                i += 1
            continue
        if ch == "/" and i + 1 < n and chars[i + 1] == "*":
            chars[i] = " "
            chars[i + 1] = " "
            i += 2
            while i < n:
                if chars[i] == "*" and i + 1 < n and chars[i + 1] == "/":
                    chars[i] = " "
                    chars[i + 1] = " "
                    i += 2
                    break
                if chars[i] != "\n":
                    chars[i] = " "
                i += 1
            continue
        i += 1
    return "".join(chars)


def patch_java_hidden_field_reads(text: str, path: Path, field_name: str) -> Tuple[str, int]:
    """Replace RHS reads of `<receiver>.<field_name>` with a safe reflection helper call."""
    helper_name, helper_code = JAVA_SAFE_FIELD_HELPERS[field_name]
    masked = mask_java_comments_and_strings(text)

    # Match dotted receiver chain ending with .<field_name>
    pattern = re.compile(
        rf"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.{re.escape(field_name)}\b"
    )
    replacements: List[Tuple[int, int, str]] = []
    for m in pattern.finditer(masked):
        receiver = m.group(1)
        if receiver in {"this", "super"}:
            continue
        # Skip package/import statements or already-wrapped helper calls
        line_start = text.rfind("\n", 0, m.start()) + 1
        line_prefix = masked[line_start : m.start()].lstrip()
        if line_prefix.startswith(("import ", "package ")):
            continue
        if f"{helper_name}(" in text[max(0, m.start() - len(helper_name) - 4) : m.start()]:
            continue
        # Skip if LHS of assignment (=, +=, etc.) or increment/decrement (++, --)
        after_match = masked[m.end() : m.end() + 8].lstrip()
        if after_match.startswith(("++", "--")):
            continue
        if re.match(r"^(?:[+\-*/%&|^]|<<|>>|>>>)?=(?!=)", after_match):
            continue
        # Skip if preceded by ++/-- or a dot/identifier
        if m.start() > 0 and (text[m.start() - 1] == "." or text[m.start() - 1].isalnum()):
            continue
        if line_prefix.endswith(("++", "--")):
            continue
        # Skip if this is inside our own injected helper method
        if f"private static" in text[max(0, m.start() - 600) : m.start()] and helper_name in text[max(0, m.start() - 600) : m.start()]:
            continue

        orig_receiver = text[m.start(1) : m.end(1)]
        replacements.append((m.start(), m.end(), f"{helper_name}({orig_receiver})"))

    if not replacements:
        return text, 0

    out = []
    pos = 0
    for start, end, repl in replacements:
        out.append(text[pos:start])
        out.append(repl)
        pos = end
    out.append(text[pos:])
    updated = "".join(out)

    # Inject helper method into the top-level class body if not already present
    if f"{helper_name}(" not in text:
        brace_idx = find_top_level_class_open_brace(updated)
        if brace_idx == -1:
            print(f"WARNING: Could not find top-level class body in {path} for {helper_name}; skipping file.")
            return text, 0
        updated = updated[: brace_idx + 1] + helper_code + updated[brace_idx + 1 :]

    print(f"PATCHED {len(replacements)} hidden field read(s) of '.{field_name}' in {path}")
    return updated, len(replacements)


def patch_java_hidden_fields(engine_dir: Path) -> int:
    """Safely patch direct hidden field reads in Bcore Java sources (Android 13+ compatible)."""
    java_root = engine_dir / "Bcore/src/main/java"
    if not java_root.exists():
        print(f"NOTICE: Java directory not found at {java_root}")
        return 0

    java_files = sorted(java_root.rglob("*.java"))
    total = 0
    for p in java_files:
        orig = p.read_text(encoding="utf-8", errors="ignore")
        if "pastSigningCertificates" not in orig and "baseCodePath" not in orig:
            continue

        for field_name in ("pastSigningCertificates", "baseCodePath"):
            if field_name in orig:
                print_context(p, orig, field_name, radius=14)

        updated = orig
        file_patches = 0
        for field_name in ("pastSigningCertificates", "baseCodePath"):
            # Patch pastSigningCertificates everywhere in Bcore Java;
            # patch baseCodePath specifically in BPackage.java (where PackageParser.Package is read)
            if field_name == "baseCodePath" and p.name != "BPackage.java":
                continue
            if field_name in updated:
                updated, count = patch_java_hidden_field_reads(updated, p, field_name)
                file_patches += count

        if file_patches > 0 and updated != orig:
            p.write_text(updated, encoding="utf-8")
            total += file_patches

    print(f"=== NewBlackbox Java hidden-field patch summary: {total} replacement(s) applied ===")
    return total


BRANDING_REPLACEMENTS = [
    ("BlackBox Core", "PocketSpace Core"),
    ("Blackbox Core", "PocketSpace Core"),
    ("Core services are running", "PocketSpace Core is running"),
    ("BlackBox is running", "PocketSpace is running"),
    ("BlackBox virtual", "PocketSpace virtual"),
]


def patch_branding_strings(engine_dir: Path) -> int:
    """Rename BlackBox Core foreground notification strings to PocketSpace Core."""
    roots = [
        engine_dir / "Bcore/src/main/java",
        engine_dir / "Bcore/src/main/res",
    ]
    total = 0
    for root in roots:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in {".java", ".kt", ".xml"}:
                continue
            orig = p.read_text(encoding="utf-8", errors="ignore")
            updated = orig
            file_hits = 0
            for old, new in BRANDING_REPLACEMENTS:
                count = updated.count(old)
                if count > 0:
                    updated = updated.replace(old, new)
                    file_hits += count
            if file_hits > 0 and updated != orig:
                print_context(p, orig, "BlackBox Core", radius=4)
                p.write_text(updated, encoding="utf-8")
                print(f"PATCHED branding ({file_hits} replacement(s)) in {p}")
                total += file_hits
    print(f"=== NewBlackbox branding patch summary: {total} replacement(s) applied ===")
    return total


LAUNCHER_WATCHDOG_FIELDS = """
    private final android.os.Handler _psLaunchHandler = new android.os.Handler(android.os.Looper.getMainLooper());
    private final Runnable _psLaunchWatchdog = new Runnable() {
        @Override
        public void run() {
            if (!isFinishing() && !isDestroyed()) {
                android.util.Log.w("SplashScreen", "Watchdog timeout reached in LauncherActivity; finishing");
                android.widget.Toast.makeText(
                    LauncherActivity.this,
                    "App took too long to open. Please try again.",
                    android.widget.Toast.LENGTH_SHORT
                ).show();
                finish();
            }
        }
    };
"""


def inject_after_method_open_brace(text: str, method_pattern: str, snippet: str) -> Tuple[str, bool]:
    """Insert snippet immediately after the opening '{' of a matching method declaration."""
    m = re.search(method_pattern, text)
    if not m:
        return text, False
    brace_idx = text.find("{", m.start())
    if brace_idx == -1:
        return text, False
    # If the method begins with super.<method>(...), insert right after that statement so Java stays valid.
    after = text[brace_idx + 1 :]
    super_match = re.match(r"\s*(super\.\w+\([^;]*\);)", after)
    if super_match:
        insert_pos = brace_idx + 1 + super_match.end()
    else:
        insert_pos = brace_idx + 1
    updated = text[:insert_pos] + "\n" + snippet + "\n" + text[insert_pos:]
    return updated, True


def patch_launcher_watchdog(engine_dir: Path) -> int:
    """Prevent LauncherActivity from hanging forever on a stuck splash screen."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/app/LauncherActivity.java"
    if not path.exists():
        print(f"NOTICE: LauncherActivity.java not found at {path}")
        return 0
    orig = path.read_text(encoding="utf-8", errors="ignore")
    print_context(path, orig, "onCreate", radius=14)
    print_context(path, orig, "launchAppAsync", radius=24)
    print_context(path, orig, "Missing launch intent or package name", radius=14)
    print_context(path, orig, "LauncherActivity.launch()", radius=14)

    if "_psLaunchWatchdog" in orig:
        print(f"SKIP: LauncherActivity watchdog already applied in {path}")
        return 0

    brace_idx = find_top_level_class_open_brace(orig)
    if brace_idx == -1:
        print(f"WARNING: Could not find class brace in {path}; skipping watchdog patch.")
        return 0

    updated = orig[: brace_idx + 1] + LAUNCHER_WATCHDOG_FIELDS + orig[brace_idx + 1 :]

    # Schedule 20s watchdog in onCreate() so heavy cold starts (Play Store / Brave) do not abort prematurely
    updated, ok_create = inject_after_method_open_brace(
        updated,
        r"\b(?:protected|public)\s+void\s+onCreate\s*\([^)]*\)",
        "        _psLaunchHandler.removeCallbacks(_psLaunchWatchdog);\n"
        "        _psLaunchHandler.postDelayed(_psLaunchWatchdog, 20000L);",
    )
    if not ok_create:
        print(f"WARNING: Could not locate onCreate() in {path}; skipping watchdog patch.")
        return 0

    # Cancel watchdog in onPause()
    cancel_stmt = "        _psLaunchHandler.removeCallbacks(_psLaunchWatchdog);"
    if re.search(r"\b(?:protected|public)\s+void\s+onPause\s*\(\s*\)", updated):
        updated, _ = inject_after_method_open_brace(
            updated,
            r"\b(?:protected|public)\s+void\s+onPause\s*\(\s*\)",
            cancel_stmt,
        )
    else:
        close_idx = updated.rfind("}")
        if close_idx != -1:
            updated = (
                updated[:close_idx]
                + "\n    @Override\n    protected void onPause() {\n"
                + "        _psLaunchHandler.removeCallbacks(_psLaunchWatchdog);\n"
                + "        super.onPause();\n    }\n"
                + updated[close_idx:]
            )

    # Cancel watchdog in onDestroy()
    if re.search(r"\b(?:protected|public)\s+void\s+onDestroy\s*\(\s*\)", updated):
        updated, _ = inject_after_method_open_brace(
            updated,
            r"\b(?:protected|public)\s+void\s+onDestroy\s*\(\s*\)",
            cancel_stmt,
        )
    else:
        close_idx = updated.rfind("}")
        if close_idx != -1:
            updated = (
                updated[:close_idx]
                + "\n    @Override\n    protected void onDestroy() {\n"
                + "        _psLaunchHandler.removeCallbacks(_psLaunchWatchdog);\n"
                + "        super.onDestroy();\n    }\n"
                + updated[close_idx:]
            )

    path.write_text(updated, encoding="utf-8")
    print(f"PATCHED LauncherActivity 20s watchdog in {path}")
    return 1


def patch_launcher_null_package(engine_dir: Path) -> int:
    """Fix Brave / <activity-alias> immediate close: derive pkg from intent.getComponent() when getPackage() is null."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/app/LauncherActivity.java"
    if not path.exists():
        print(f"NOTICE: LauncherActivity.java not found at {path}")
        return 0
    orig = path.read_text(encoding="utf-8", errors="ignore")
    if "_psLauncherNullPkgFix" in orig:
        print(f"SKIP: LauncherActivity null-package fix already applied in {path}")
        return 0

    pat = re.compile(r"([ \t]*)(final\s+)?String\s+([A-Za-z_]\w*)\s*=\s*([A-Za-z_]\w*)\.getPackage\s*\(\s*\)\s*;")
    patches = 0

    def repl(m: re.Match) -> str:
        nonlocal patches
        indent, final_kw, pkg_var, intent_var = m.group(1), (m.group(2) or ""), m.group(3), m.group(4)
        patches += 1
        return (
            f"{indent}// _psLauncherNullPkgFix\n"
            f"{indent}{final_kw}String {pkg_var} = ({intent_var} != null && {intent_var}.getPackage() != null && !{intent_var}.getPackage().isEmpty())\n"
            f"{indent}    ? {intent_var}.getPackage()\n"
            f"{indent}    : (({intent_var} != null && {intent_var}.getComponent() != null) ? {intent_var}.getComponent().getPackageName() : null);\n"
            f"{indent}if ({intent_var} != null && ({intent_var}.getPackage() == null || {intent_var}.getPackage().isEmpty()) && {pkg_var} != null && !{pkg_var}.isEmpty()) {{\n"
            f"{indent}    try {{ {intent_var}.setPackage({pkg_var}); }} catch (Throwable ignored) {{}}\n"
            f"{indent}}}"
        )

    updated = pat.sub(repl, orig)
    if patches == 0:
        # Fallback: handle inline `intent.getPackage()` inside launch(Intent intent, int userId)
        m_launch = re.search(
            r"public\s+static\s+void\s+launch\s*\(\s*(?:final\s+)?Intent\s+([A-Za-z_]\w*)\s*,[^)]*\)\s*\{",
            orig,
        )
        if m_launch:
            iv = m_launch.group(1)
            inject = (
                f"\n        // _psLauncherNullPkgFix\n"
                f"        if ({iv} != null && ({iv}.getPackage() == null || {iv}.getPackage().isEmpty()) && {iv}.getComponent() != null) {{\n"
                f"            try {{ {iv}.setPackage({iv}.getComponent().getPackageName()); }} catch (Throwable ignored) {{}}\n"
                f"        }}\n"
            )
            updated = orig[: m_launch.end()] + inject + orig[m_launch.end() :]
            patches = 1

    if patches > 0 and updated != orig:
        path.write_text(updated, encoding="utf-8")
        print(f"PATCHED LauncherActivity null-package derivation ({patches} site(s)) in {path}")
    else:
        print(f"NOTICE: Could not locate getPackage() in {path}; check context above.")
    return patches


def patch_bprocess_manager_null_bundle(engine_dir: Path) -> int:
    """Prevent NullPointerException in BProcessManagerService.initAppProcessL when ProviderCall returns null."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/core/system/BProcessManagerService.java"
    if not path.exists():
        print(f"NOTICE: BProcessManagerService.java not found at {path}")
        return 0
    orig = path.read_text(encoding="utf-8", errors="ignore")
    print_context(path, orig, "initAppProcessL", radius=26)

    if "_psNullBundleGuard" in orig:
        print(f"SKIP: BProcessManagerService null-bundle guard already applied in {path}")
        return 0

    m_method = re.search(
        r"\b(private|public|protected)?\s*(boolean|void)\s+initAppProcessL\s*\([^)]*\)\s*\{",
        orig,
    )
    if not m_method:
        print(f"NOTICE: Could not match initAppProcessL signature in {path}; skipping null-bundle patch.")
        return 0

    ret_type = m_method.group(2)
    ret_stmt = "return false;" if ret_type == "boolean" else "return;"
    search_start = m_method.end()
    search_window = orig[search_start : search_start + 1800]

    # Match `[final] Bundle <var> = ProviderCall.callSafely(...);`
    m_call = re.search(
        r"([ \t]*)(?:final\s+)?Bundle\s+([A-Za-z_]\w*)\s*=\s*(ProviderCall\.callSafely\s*\([^;]*\))\s*;",
        search_window,
        re.DOTALL,
    )
    if not m_call:
        print(f"NOTICE: Could not match ProviderCall.callSafely(...) assignment inside initAppProcessL; skipping.")
        return 0

    indent = m_call.group(1)
    var_name = m_call.group(2)
    call_expr = m_call.group(3)
    # Strip any trailing `final ` safely by storing retry in a non-final local variable
    raw_stmt = m_call.group(0)
    non_final_stmt = re.sub(r"\bfinal\s+", "", raw_stmt, count=1)
    guard = (
        f"{non_final_stmt}"
        f"\n{indent}// _psNullBundleGuard: retry once & avoid NPE leaving zombie ProcessRecord\n"
        f"{indent}if ({var_name} == null) {{\n"
        f"{indent}    try {{ Thread.sleep(250L); }} catch (InterruptedException ignored) {{}}\n"
        f"{indent}    {var_name} = {call_expr};\n"
        f"{indent}}}\n"
        f"{indent}if ({var_name} == null) {{\n"
        f'{indent}    android.util.Log.e("BProcessManager", "ProviderCall returned null in initAppProcessL");\n'
        f"{indent}    {ret_stmt}\n"
        f"{indent}}}\n"
    )
    abs_start = search_start + m_call.start()
    abs_end = search_start + m_call.end()
    updated = orig[:abs_start] + guard + orig[abs_end:]
    path.write_text(updated, encoding="utf-8")
    print(f"PATCHED BProcessManagerService.initAppProcessL null-bundle guard in {path}")
    return 1


def patch_package_installer_proxy(engine_dir: Path) -> int:
    """Fix Aurora Store crash: SecurityException in IPackageInstaller.getMySessions() under host UID."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/service/IPackageManagerProxy.java"
    if not path.exists():
        print(f"NOTICE: IPackageManagerProxy.java not found at {path}")
        return 0
    orig = path.read_text(encoding="utf-8", errors="ignore")
    if "getPackageInstaller" in orig:
        print_context(path, orig, "getPackageInstaller", radius=16)
        print(f"NOTICE: IPackageManagerProxy.java already mentions getPackageInstaller; skipping injection.")
        return 0
    if "_PsGetPackageInstaller" in orig:
        print(f"SKIP: _PsGetPackageInstaller already applied in {path}")
        return 0

    if "@ProxyMethod" not in orig or "extends MethodHook" not in orig:
        print(f"NOTICE: Unexpected MethodHook pattern in {path}; skipping getPackageInstaller patch.")
        return 0

    # Match hook visibility from existing MethodHook subclasses in the same file
    m_sig = re.search(
        r"\b(public|protected)\s+Object\s+hook\s*\(\s*Object\s+\w+\s*,\s*Method\s+\w+\s*,\s*Object\[\]\s+\w+\s*\)",
        orig,
    )
    vis = m_sig.group(1) if m_sig else "protected"

    # Match host pkg helper present in BlackBoxCore
    core_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/BlackBoxCore.java"
    core_text = core_path.read_text(encoding="utf-8", errors="ignore") if core_path.exists() else ""
    if "getHostPkg()" in core_text:
        host_pkg_expr = "top.niunaijun.blackbox.BlackBoxCore.getHostPkg()"
    else:
        host_pkg_expr = "top.niunaijun.blackbox.BlackBoxCore.getContext().getPackageName()"

    hook_code = f"""
    @ProxyMethod("getPackageInstaller")
    public static class _PsGetPackageInstaller extends MethodHook {{
        @Override
        {vis} Object hook(Object who, java.lang.reflect.Method method, Object[] args) throws Throwable {{
            Object raw = method.invoke(who, args);
            if (raw == null) {{
                return null;
            }}
            try {{
                final Class<?> iface = Class.forName("android.content.pm.IPackageInstaller");
                if (!iface.isInstance(raw)) {{
                    return raw;
                }}
                final Object target = raw;
                return java.lang.reflect.Proxy.newProxyInstance(
                    iface.getClassLoader(),
                    new Class<?>[]{{ iface }},
                    new java.lang.reflect.InvocationHandler() {{
                        @Override
                        public Object invoke(Object proxy, java.lang.reflect.Method m, Object[] mArgs) throws Throwable {{
                            String name = m.getName();
                            if (mArgs != null && mArgs.length > 0 && (
                                "getMySessions".equals(name) ||
                                "createSession".equals(name) ||
                                "updateSessionAppIcon".equals(name) ||
                                "updateSessionAppLabel".equals(name) ||
                                "abandonSession".equals(name) ||
                                "openSession".equals(name) ||
                                "getSessionInfo".equals(name) ||
                                "uninstall".equals(name) ||
                                "installExistingPackage".equals(name)
                            )) {{
                                String hostPkg = null;
                                String appPkg = null;
                                try {{
                                    hostPkg = {host_pkg_expr};
                                    appPkg = top.niunaijun.blackbox.app.BActivityThread.getAppPackageName();
                                }} catch (Throwable ignored) {{
                                }}
                                if (hostPkg != null && !hostPkg.isEmpty()) {{
                                    for (int i = 0; i < mArgs.length; i++) {{
                                        if (mArgs[i] instanceof String && appPkg != null && appPkg.equals(mArgs[i])) {{
                                            mArgs[i] = hostPkg;
                                        }}
                                    }}
                                }}
                            }}
                            try {{
                                return m.invoke(target, mArgs);
                            }} catch (java.lang.reflect.InvocationTargetException ite) {{
                                Throwable cause = ite.getCause() != null ? ite.getCause() : ite;
                                if (cause instanceof SecurityException) {{
                                    if ("getMySessions".equals(name) || "getAllSessions".equals(name) || "getStagedSessions".equals(name)) {{
                                        try {{
                                            Class<?> sliceCls = Class.forName("android.content.pm.ParceledListSlice");
                                            java.lang.reflect.Method emptyM = sliceCls.getMethod("emptyList");
                                            return emptyM.invoke(null);
                                        }} catch (Throwable ignored) {{
                                            try {{
                                                Class<?> sliceCls = Class.forName("android.content.pm.ParceledListSlice");
                                                return sliceCls.getConstructor(java.util.List.class).newInstance(new java.util.ArrayList<>());
                                            }} catch (Throwable ignored2) {{
                                                return null;
                                            }}
                                        }}
                                    }}
                                    if ("getSessionInfo".equals(name) || m.getReturnType() == Void.TYPE) {{
                                        return null;
                                    }}
                                }}
                                throw cause;
                            }}
                        }}
                    }}
                );
            }} catch (Throwable ignored) {{
                return raw;
            }}
        }}
    }}
"""
    close_idx = orig.rfind("}")
    if close_idx == -1:
        return 0
    updated = orig[:close_idx] + hook_code + "\n" + orig[close_idx:]
    path.write_text(updated, encoding="utf-8")
    print(f"PATCHED IPackageManagerProxy with _PsGetPackageInstaller in {path}")
    return 1


def find_matching_brace(text: str, open_idx: int) -> int:
    """Return index of matching '}' for text[open_idx] == '{', skipping comments/strings."""
    masked = mask_java_comments_and_strings(text)
    if open_idx < 0 or open_idx >= len(masked) or masked[open_idx] != "{":
        return -1
    depth = 0
    for i in range(open_idx, len(masked)):
        ch = masked[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def detect_blackbox_helpers(engine_dir: Path) -> dict:
    """Inspect NewBlackbox Java sources to pick guaranteed-valid helper expressions."""
    core_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/BlackBoxCore.java"
    act_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/app/BActivityThread.java"
    bpm_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/frameworks/BPackageManager.java"

    core_text = core_path.read_text(encoding="utf-8", errors="ignore") if core_path.exists() else ""
    act_text = act_path.read_text(encoding="utf-8", errors="ignore") if act_path.exists() else ""
    bpm_text = bpm_path.read_text(encoding="utf-8", errors="ignore") if bpm_path.exists() else ""

    host_pkg_expr = (
        "top.niunaijun.blackbox.BlackBoxCore.getHostPkg()"
        if "getHostPkg()" in core_text
        else "top.niunaijun.blackbox.BlackBoxCore.getContext().getPackageName()"
    )
    host_uid_expr = (
        "top.niunaijun.blackbox.BlackBoxCore.getHostUid()"
        if "getHostUid()" in core_text
        else "android.os.Process.myUid()"
    )
    buid_expr = (
        "top.niunaijun.blackbox.app.BActivityThread.getBUid()"
        if "getBUid()" in act_text
        else "-1"
    )
    app_pkg_expr = (
        "top.niunaijun.blackbox.app.BActivityThread.getAppPackageName()"
        if "getAppPackageName()" in act_text
        else "null"
    )
    user_id_expr = (
        "top.niunaijun.blackbox.app.BActivityThread.getUserId()"
        if "getUserId()" in act_text
        else "0"
    )
    bpm_exists = bpm_path.exists()
    bpm_has_get_pkgs_for_uid = bpm_exists and bool(re.search(r"\bgetPackagesForUid\s*\(", bpm_text))
    bpm_has_get_pkg_info = bpm_exists and bool(re.search(r"\bgetPackageInfo\s*\(", bpm_text))

    return {
        "host_pkg_expr": host_pkg_expr,
        "host_uid_expr": host_uid_expr,
        "buid_expr": buid_expr,
        "app_pkg_expr": app_pkg_expr,
        "user_id_expr": user_id_expr,
        "bpm_exists": bpm_exists,
        "bpm_has_get_pkgs_for_uid": bpm_has_get_pkgs_for_uid,
        "bpm_has_get_pkg_info": bpm_has_get_pkg_info,
    }


def detect_hook_visibility(orig: str) -> str:
    m_sig = re.search(
        r"\b(public|protected)\s+Object\s+hook\s*\(\s*Object\s+\w+\s*,\s*(?:java\.lang\.reflect\.)?Method\s+\w+\s*,\s*Object\[\]\s+\w+\s*\)",
        orig,
    )
    return m_sig.group(1) if m_sig else "protected"


def has_proxy_method_annotation(orig: str, method_name: str) -> bool:
    masked = mask_java_comments_and_strings(orig)
    # Use raw text for matching string literals inside @ProxyMethod/@ProxyMethods
    single_pat = rf'@ProxyMethod\s*\(\s*"{re.escape(method_name)}"\s*\)'
    multi_pat = rf'@ProxyMethods\s*\(\s*\{{[^}}]*"{re.escape(method_name)}"[^}}]*\}}\s*\)'
    for pat in (single_pat, multi_pat):
        for m in re.finditer(pat, orig):
            # Skip commented-out annotations
            line_start = orig.rfind("\n", 0, m.start()) + 1
            if "//" in orig[line_start : m.start()]:
                continue
            if masked[m.start()] == " ":
                continue
            return True
    return False


def wrap_or_inject_proxy_method(
    orig: str,
    method_name: str,
    class_name: str,
    wrapper_body: str,
    standalone_body: str,
    marker: str,
) -> Tuple[str, str]:
    """Wrap an existing @ProxyMethod('<method_name>') hook(...) via _psOrigHook, or inject a new static hook class.

    Returns (updated_text, status) where status is 'wrapped', 'injected', 'skipped', or 'unsupported'.
    """
    if marker in orig:
        return orig, "skipped"

    vis_default = detect_hook_visibility(orig)

    # Check if single @ProxyMethod("<method_name>") exists
    single_pat = re.compile(rf'@ProxyMethod\s*\(\s*"{re.escape(method_name)}"\s*\)')
    m_ann = None
    for m in single_pat.finditer(orig):
        line_start = orig.rfind("\n", 0, m.start()) + 1
        if "//" in orig[line_start : m.start()]:
            continue
        m_ann = m
        break

    if m_ann is not None:
        m_cls = re.search(r"\bclass\s+[A-Za-z_]\w*[^{]*\{", orig[m_ann.end() : m_ann.end() + 400])
        if not m_cls:
            return orig, "unsupported"
        cls_open = m_ann.end() + m_cls.end() - 1
        cls_close = find_matching_brace(orig, cls_open)
        if cls_close == -1:
            return orig, "unsupported"

        cls_body = orig[cls_open + 1 : cls_close]
        if "_psOrigHook" in cls_body:
            return orig, "skipped"

        hook_pat = re.compile(
            r"((?:[ \t]*@Override[ \t]*\r?\n)?)"
            r"([ \t]*(public|protected)[ \t]+Object[ \t]+hook[ \t]*\("
            r"[ \t]*Object[ \t]+[A-Za-z_]\w*[ \t]*,"
            r"[ \t]*(?:java\.lang\.reflect\.)?Method[ \t]+[A-Za-z_]\w*[ \t]*,"
            r"[ \t]*Object\[\][ \t]+[A-Za-z_]\w*[ \t]*\)"
            r"(?:[ \t]*throws[ \t]+[^{]+)?[ \t]*\{)",
            re.MULTILINE,
        )
        m_hook = hook_pat.search(cls_body)
        if not m_hook:
            return orig, "unsupported"

        vis = m_hook.group(3)
        orig_sig = m_hook.group(2)
        renamed_sig = re.sub(r"\bhook\b", "_psOrigHook", orig_sig, count=1)
        wrapper_code = (
            f"        // {marker}\n"
            f"        @Override\n"
            f"        {vis} Object hook(Object who, java.lang.reflect.Method method, Object[] args) throws Throwable {{\n"
            f"{wrapper_body}\n"
            f"        }}\n\n"
        )
        new_cls_body = (
            cls_body[: m_hook.start()]
            + wrapper_code
            + renamed_sig
            + cls_body[m_hook.end() :]
        )
        updated = orig[: cls_open + 1] + new_cls_body + orig[cls_close:]
        return updated, "wrapped"

    # Check if method is already inside a multi-@ProxyMethods({...}) class
    if has_proxy_method_annotation(orig, method_name):
        return orig, "unsupported"

    # Inject a new @ProxyMethod static class before final '}'
    close_idx = orig.rfind("}")
    if close_idx == -1:
        return orig, "unsupported"
    hook_code = f"""
    // {marker}
    @ProxyMethod("{method_name}")
    public static class {class_name} extends MethodHook {{
        @Override
        {vis_default} Object hook(Object who, java.lang.reflect.Method method, Object[] args) throws Throwable {{
{standalone_body}
        }}
    }}
"""
    updated = orig[:close_idx] + hook_code + "\n" + orig[close_idx:]
    return updated, "injected"


def can_override_stub_invoke(java_root: Path, target_src: str) -> Tuple[bool, bool]:
    """Return (stub_can_override, target_has_own_invoke) by inspecting ClassInvocationStub & BinderInvocationStub."""
    stub_can_override = False
    stub_final = False
    invoke_sig_pat = re.compile(
        r"\bObject\s+invoke\s*\(\s*Object\s+\w+\s*,\s*(?:java\.lang\.reflect\.)?Method\s+\w+\s*,\s*Object\[\]\s+\w+\s*\)"
    )
    final_invoke_pat = re.compile(
        r"\bfinal\s+Object\s+invoke\s*\(\s*Object\s+\w+\s*,\s*(?:java\.lang\.reflect\.)?Method\s+\w+\s*,\s*Object\[\]\s+\w+\s*\)"
    )
    for sp in java_root.rglob("ClassInvocationStub.java"):
        stext = mask_java_comments_and_strings(sp.read_text(encoding="utf-8", errors="ignore"))
        if final_invoke_pat.search(stext):
            stub_final = True
        elif invoke_sig_pat.search(stext):
            stub_can_override = True
    for sp in java_root.rglob("BinderInvocationStub.java"):
        stext = mask_java_comments_and_strings(sp.read_text(encoding="utf-8", errors="ignore"))
        if final_invoke_pat.search(stext):
            stub_final = True
    if stub_final:
        stub_can_override = False
    has_own_invoke = bool(invoke_sig_pat.search(mask_java_comments_and_strings(target_src)))
    return stub_can_override, has_own_invoke


def patch_uid_package_mapping(engine_dir: Path) -> int:
    """Fix microG Gmail sign-in ANR: SecurityException UID [10001] != com.google.android.gms (seems to be host pkg)."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/service/IPackageManagerProxy.java"
    bpms_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/core/system/pm/BPackageManagerService.java"

    if bpms_path.exists():
        bpms_text = bpms_path.read_text(encoding="utf-8", errors="ignore")
        for needle in ("getPackagesForUid", "getNameForUid", "getPackageUid"):
            if needle in bpms_text:
                print_context(bpms_path, bpms_text, needle, radius=14)

    if not path.exists():
        print(f"NOTICE: IPackageManagerProxy.java not found at {path}")
        return 0

    orig = path.read_text(encoding="utf-8", errors="ignore")
    for needle in ("getPackagesForUid", "getNameForUid", "getPackageUid"):
        if needle in orig:
            print_context(path, orig, needle, radius=16)

    if "@ProxyMethod" not in orig or "extends MethodHook" not in orig:
        print(f"NOTICE: Unexpected MethodHook pattern in {path}; skipping UID/package mapping patch.")
        return 0

    h = detect_blackbox_helpers(engine_dir)
    helper_name = "_psResolveVirtualPackagesForUid"
    helper_code = f"""
    private static final ThreadLocal<Boolean> _psInUidResolve = new ThreadLocal<>();

    private static String[] {helper_name}(int uid) {{
        if (Boolean.TRUE.equals(_psInUidResolve.get())) {{
            return null;
        }}
        _psInUidResolve.set(Boolean.TRUE);
        try {{
            String hostPkg = null;
            String appPkg = null;
            int hostUid = -1;
            int bUid = -1;
            int userId = 0;
            try {{
                hostPkg = {h['host_pkg_expr']};
                appPkg = {h['app_pkg_expr']};
                hostUid = {h['host_uid_expr']};
                bUid = {h['buid_expr']};
                userId = {h['user_id_expr']};
            }} catch (Throwable ignored) {{
            }}
            // 1. Ask BPackageManager for virtual UID ownership first (try both 1-arg and 2-arg signatures)
            try {{
                Class<?> bpmCls = Class.forName("top.niunaijun.blackbox.fake.frameworks.BPackageManager");
                Object bpm = bpmCls.getMethod("get").invoke(null);
                if (bpm != null) {{
                    Object val = null;
                    try {{
                        java.lang.reflect.Method m1 = bpmCls.getMethod("getPackagesForUid", int.class);
                        val = m1.invoke(bpm, uid);
                    }} catch (NoSuchMethodException ignored) {{
                        try {{
                            java.lang.reflect.Method m2 = bpmCls.getMethod("getPackagesForUid", int.class, int.class);
                            val = m2.invoke(bpm, uid, userId);
                        }} catch (Throwable ignored2) {{
                        }}
                    }}
                    if (val instanceof String[]) {{
                        String[] arr = (String[]) val;
                        if (arr.length > 0) {{
                            boolean onlyHost = (hostPkg != null && arr.length == 1 && hostPkg.equals(arr[0]));
                            if (!onlyHost) {{
                                return arr;
                            }}
                        }}
                    }}
                    // 1b. Scan installed virtual apps by uid when getPackagesForUid returns empty or hostPkg
                    try {{
                        java.lang.reflect.Method listM = bpmCls.getMethod("getInstalledApplications", int.class, int.class);
                        Object listObj = listM.invoke(bpm, 0, userId);
                        if (listObj instanceof java.util.List) {{
                            java.util.List<String> matched = new java.util.ArrayList<>();
                            for (Object item : (java.util.List<?>) listObj) {{
                                if (item instanceof android.content.pm.ApplicationInfo) {{
                                    android.content.pm.ApplicationInfo ai = (android.content.pm.ApplicationInfo) item;
                                    if (ai.uid == uid && ai.packageName != null && (hostPkg == null || !hostPkg.equals(ai.packageName))) {{
                                        matched.add(ai.packageName);
                                    }}
                                }}
                            }}
                            if (!matched.isEmpty()) {{
                                return matched.toArray(new String[0]);
                            }}
                        }}
                    }} catch (Throwable ignored3) {{
                    }}
                }}
            }} catch (Throwable ignored) {{
            }}
            // 2. If running inside a virtual app and queried UID is this app's virtual/host UID, return appPkg
            if (appPkg != null && !appPkg.isEmpty() && (hostPkg == null || !hostPkg.equals(appPkg))) {{
                if ((bUid > 0 && uid == bUid) || (hostUid > 0 && uid == hostUid) || uid == android.os.Process.myUid()) {{
                    return new String[]{{ appPkg }};
                }}
            }}
            return null;
        }} finally {{
            _psInUidResolve.set(Boolean.FALSE);
        }}
    }}

    private static boolean _psOnlyHostPkg(Object result) {{
        String hostPkg = null;
        try {{
            hostPkg = {h['host_pkg_expr']};
        }} catch (Throwable ignored) {{
        }}
        if (hostPkg == null || hostPkg.isEmpty()) {{
            return false;
        }}
        if (result instanceof String) {{
            return hostPkg.equals(result);
        }}
        if (result instanceof String[]) {{
            String[] arr = (String[]) result;
            return arr.length == 1 && hostPkg.equals(arr[0]);
        }}
        return false;
    }}
"""

    updated = orig
    patches = 0

    if helper_name not in updated:
        brace_idx = find_top_level_class_open_brace(updated)
        if brace_idx == -1:
            print(f"WARNING: Could not find top-level class brace in {path}; skipping UID/package patch.")
            return 0
        updated = updated[: brace_idx + 1] + helper_code + updated[brace_idx + 1 :]

    pkgs_wrap_body = f"""            if (args != null && args.length > 0 && args[0] instanceof Integer) {{
                int _psUid = (Integer) args[0];
                String[] _psVirtual = {helper_name}(_psUid);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual;
                }}
            }}
            Object _psRes = _psOrigHook(who, method, args);
            if ((_psRes == null || (_psRes instanceof String[] && ((String[]) _psRes).length == 0) || _psOnlyHostPkg(_psRes))
                    && args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual;
                }}
            }}
            return _psRes;"""

    pkgs_standalone_body = f"""            if (args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual;
                }}
            }}
            Object _psRes = method.invoke(who, args);
            if ((_psRes == null || (_psRes instanceof String[] && ((String[]) _psRes).length == 0) || _psOnlyHostPkg(_psRes))
                    && args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual;
                }}
            }}
            return _psRes;"""

    updated, st1 = wrap_or_inject_proxy_method(
        updated,
        method_name="getPackagesForUid",
        class_name="_PsGetPackagesForUid",
        wrapper_body=pkgs_wrap_body,
        standalone_body=pkgs_standalone_body,
        marker="_psUidPkgMap_getPackagesForUid",
    )
    print(f"UID patch getPackagesForUid: {st1} in {path}")
    if st1 in {"wrapped", "injected"}:
        patches += 1

    name_wrap_body = f"""            if (args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual[0];
                }}
            }}
            Object _psRes = _psOrigHook(who, method, args);
            if ((_psRes == null || _psOnlyHostPkg(_psRes))
                    && args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual[0];
                }}
            }}
            return _psRes;"""

    name_standalone_body = f"""            if (args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual[0];
                }}
            }}
            Object _psRes = method.invoke(who, args);
            if ((_psRes == null || _psOnlyHostPkg(_psRes))
                    && args != null && args.length > 0 && args[0] instanceof Integer) {{
                String[] _psVirtual = {helper_name}((Integer) args[0]);
                if (_psVirtual != null && _psVirtual.length > 0) {{
                    return _psVirtual[0];
                }}
            }}
            return _psRes;"""

    updated, st2 = wrap_or_inject_proxy_method(
        updated,
        method_name="getNameForUid",
        class_name="_PsGetNameForUid",
        wrapper_body=name_wrap_body,
        standalone_body=name_standalone_body,
        marker="_psUidPkgMap_getNameForUid",
    )
    print(f"UID patch getNameForUid: {st2} in {path}")
    if st2 in {"wrapped", "injected"}:
        patches += 1

    pkg_uid_wrap_body = f"""            if (args != null && args.length > 0 && args[0] instanceof String) {{
                String _psPkg = (String) args[0];
                try {{
                    String _psApp = {h['app_pkg_expr']};
                    String _psHost = {h['host_pkg_expr']};
                    int _psBUid = {h['buid_expr']};
                    if (_psApp != null && _psApp.equals(_psPkg) && (_psHost == null || !_psHost.equals(_psPkg)) && _psBUid > 0) {{
                        return _psBUid;
                    }}
                }} catch (Throwable ignored) {{
                }}
            }}
            return _psOrigHook(who, method, args);"""

    pkg_uid_standalone_body = f"""            if (args != null && args.length > 0 && args[0] instanceof String) {{
                String _psPkg = (String) args[0];
                try {{
                    String _psApp = {h['app_pkg_expr']};
                    String _psHost = {h['host_pkg_expr']};
                    int _psBUid = {h['buid_expr']};
                    if (_psApp != null && _psApp.equals(_psPkg) && (_psHost == null || !_psHost.equals(_psPkg)) && _psBUid > 0) {{
                        return _psBUid;
                    }}
                }} catch (Throwable ignored) {{
                }}
            }}
            return method.invoke(who, args);"""

    updated, st3 = wrap_or_inject_proxy_method(
        updated,
        method_name="getPackageUid",
        class_name="_PsGetPackageUid",
        wrapper_body=pkg_uid_wrap_body,
        standalone_body=pkg_uid_standalone_body,
        marker="_psUidPkgMap_getPackageUid",
    )
    print(f"UID patch getPackageUid: {st3} in {path}")
    if st3 in {"wrapped", "injected"}:
        patches += 1

    # Also install an unbypassable invoke() override on IPackageManagerProxy so @ProxyMethods({...})
    # cannot skip getPackagesForUid / getNameForUid / getNameForUids / getPackageUid.
    if "_psUidPkgInvokeIntercept" not in updated:
        can_override_invoke, has_own_invoke = can_override_stub_invoke(
            engine_dir / "Bcore/src/main/java", updated
        )
        if can_override_invoke and not has_own_invoke:
            close_idx = updated.rfind("}")
            if close_idx != -1:
                invoke_override = f"""
    // _psUidPkgInvokeIntercept
    @Override
    public Object invoke(Object proxy, java.lang.reflect.Method method, Object[] args) throws Throwable {{
        String _psMName = method != null ? method.getName() : "";
        if (("getPackagesForUid".equals(_psMName) || "getNameForUid".equals(_psMName))
                && args != null && args.length > 0 && args[0] instanceof Integer) {{
            String[] _psVirtual = {helper_name}((Integer) args[0]);
            if (_psVirtual != null && _psVirtual.length > 0) {{
                return "getNameForUid".equals(_psMName) ? _psVirtual[0] : _psVirtual;
            }}
        }}
        if ("getPackageUid".equals(_psMName) && args != null && args.length > 0 && args[0] instanceof String) {{
            try {{
                String _psPkg = (String) args[0];
                String _psApp = {h['app_pkg_expr']};
                String _psHost = {h['host_pkg_expr']};
                int _psBUid = {h['buid_expr']};
                if (_psApp != null && _psApp.equals(_psPkg) && (_psHost == null || !_psHost.equals(_psPkg)) && _psBUid > 0) {{
                    return _psBUid;
                }}
            }} catch (Throwable ignored) {{
            }}
        }}
        Object _psRes = super.invoke(proxy, method, args);
        if ("getNameForUids".equals(_psMName) && _psRes instanceof String[] && args != null && args.length > 0 && args[0] instanceof int[]) {{
            int[] _psUids = (int[]) args[0];
            String[] _psNames = (String[]) _psRes;
            int _psLen = Math.min(_psUids.length, _psNames.length);
            for (int _psI = 0; _psI < _psLen; _psI++) {{
                if (_psNames[_psI] == null || _psOnlyHostPkg(_psNames[_psI])) {{
                    String[] _psVirtual = {helper_name}(_psUids[_psI]);
                    if (_psVirtual != null && _psVirtual.length > 0) {{
                        _psNames[_psI] = _psVirtual[0];
                    }}
                }}
            }}
            return _psNames;
        }}
        if (("getPackagesForUid".equals(_psMName) || "getNameForUid".equals(_psMName))
                && (_psRes == null || _psOnlyHostPkg(_psRes) || (_psRes instanceof String[] && ((String[]) _psRes).length == 0))
                && args != null && args.length > 0 && args[0] instanceof Integer) {{
            String[] _psVirtual = {helper_name}((Integer) args[0]);
            if (_psVirtual != null && _psVirtual.length > 0) {{
                return "getNameForUid".equals(_psMName) ? _psVirtual[0] : _psVirtual;
            }}
        }}
        return _psRes;
    }}
"""
                updated = updated[:close_idx] + invoke_override + "\n" + updated[close_idx:]
                patches += 1
                print(f"UID patch invoke() override injected in {path}")
        else:
            print(f"NOTICE: Skipping invoke() override (can_override={can_override_invoke}, has_own={has_own_invoke}) in {path}")

    if patches > 0 and updated != orig:
        path.write_text(updated, encoding="utf-8")
    print(f"=== NewBlackbox UID/package mapping patch summary: {patches} hook(s) updated ===")
    return patches


def patch_connectivity_manager_proxy(engine_dir: Path) -> int:
    """Fix Host Play Store (Finsky) Cronet/HttpEngine SIGABRT & Chromium crashes on getNetworkInfoForUid SecurityException."""
    java_root = engine_dir / "Bcore/src/main/java"
    if not java_root.exists():
        return 0
    candidates = sorted(java_root.rglob("IConnectivityManagerProxy.java"))
    if not candidates:
        print("NOTICE: IConnectivityManagerProxy.java not found; skipping ConnectivityManager patch.")
        return 0

    h = detect_blackbox_helpers(engine_dir)
    total = 0
    for path in candidates:
        orig = path.read_text(encoding="utf-8", errors="ignore")
        if "_psConnSafetyPatch" in orig:
            print(f"SKIP: _psConnSafetyPatch already applied in {path}")
            continue
        stub_can_override, has_own_invoke = can_override_stub_invoke(java_root, orig)
        if not stub_can_override or has_own_invoke:
            print(f"NOTICE: Using @ProxyMethod injection fallback for {path} (can_override={stub_can_override}, has_own={has_own_invoke})")
            # Fallback to @ProxyMethod("getNetworkInfoForUid")
            if "@ProxyMethod" in orig and "extends MethodHook" in orig:
                wrapper_body = f"""            Object[] _psArgs = args != null ? args.clone() : null;
            if (_psArgs != null && _psArgs.length >= 2 && _psArgs[1] instanceof Integer) {{
                try {{
                    _psArgs[1] = {h['host_uid_expr']};
                }} catch (Throwable ignored) {{
                }}
            }}
            try {{
                return _psOrigHook(who, method, _psArgs);
            }} catch (Throwable _psErr) {{
                return null;
            }}"""
                standalone_body = f"""            Object[] _psArgs = args != null ? args.clone() : null;
            if (_psArgs != null && _psArgs.length >= 2 && _psArgs[1] instanceof Integer) {{
                try {{
                    _psArgs[1] = {h['host_uid_expr']};
                }} catch (Throwable ignored) {{
                }}
            }}
            try {{
                return method.invoke(who, _psArgs);
            }} catch (Throwable _psErr) {{
                return null;
            }}"""
                updated, st = wrap_or_inject_proxy_method(
                    orig,
                    method_name="getNetworkInfoForUid",
                    class_name="_PsGetNetworkInfoForUid",
                    wrapper_body=wrapper_body,
                    standalone_body=standalone_body,
                    marker="_psConnSafetyPatch",
                )
                if st in {"wrapped", "injected"}:
                    path.write_text(updated, encoding="utf-8")
                    total += 1
                    print(f"PATCHED getNetworkInfoForUid ({st}) in {path}")
            continue

        close_idx = orig.rfind("}")
        if close_idx == -1:
            continue
        invoke_patch = f"""
    // _psConnSafetyPatch
    @Override
    public Object invoke(Object proxy, java.lang.reflect.Method method, Object[] args) throws Throwable {{
        String _psMName = method != null ? method.getName() : "";
        if ("getNetworkInfoForUid".equals(_psMName) && args != null && args.length >= 2 && args[1] instanceof Integer) {{
            Object[] _psArgs = args.clone();
            try {{
                _psArgs[1] = {h['host_uid_expr']};
            }} catch (Throwable ignored) {{
            }}
            try {{
                return super.invoke(proxy, method, _psArgs);
            }} catch (Throwable _psErr) {{
                return null;
            }}
        }}
        try {{
            return super.invoke(proxy, method, args);
        }} catch (SecurityException _psSec) {{
            if (_psMName.startsWith("getNetworkInfo") || "getActiveNetworkInfo".equals(_psMName)
                    || "getNetworkCapabilities".equals(_psMName) || "getLinkProperties".equals(_psMName)
                    || "getActiveNetwork".equals(_psMName)) {{
                return null;
            }}
            if ("getAllNetworks".equals(_psMName)) {{
                return new android.net.Network[0];
            }}
            throw _psSec;
        }}
    }}
"""
        updated = orig[:close_idx] + invoke_patch + "\n" + orig[close_idx:]
        path.write_text(updated, encoding="utf-8")
        total += 1
        print(f"PATCHED IConnectivityManagerProxy invoke() safety wrapper in {path}")

    print(f"=== NewBlackbox ConnectivityManager patch summary: {total} file(s) patched ===")
    return total


def build_safe_appops_helpers_java(h: dict) -> str:
    """Return Java static helper methods that safely return MODE_ALLOWED matching exact interface return types."""
    return f"""
    private static Object _psCreateAllowedSyncNotedAppOp(Object[] _psArgs) {{
        int _psOpCode = 0;
        String _psPkg = null;
        if (_psArgs != null) {{
            if (_psArgs.length > 0 && _psArgs[0] instanceof Integer) {{
                int _psRaw = (Integer) _psArgs[0];
                if (_psRaw >= 0) {{
                    _psOpCode = _psRaw;
                }}
            }}
            for (Object _psArg : _psArgs) {{
                if (_psArg instanceof String && !((String) _psArg).isEmpty()) {{
                    _psPkg = (String) _psArg;
                    break;
                }}
            }}
        }}
        try {{
            Class<?> _psCls = Class.forName("android.app.SyncNotedAppOp");
            Object _psObj = null;
            for (java.lang.reflect.Constructor<?> _psC : _psCls.getDeclaredConstructors()) {{
                Class<?>[] _psPt = _psC.getParameterTypes();
                try {{
                    _psC.setAccessible(true);
                    if (_psPt.length == 2 && _psPt[0] == int.class && _psPt[1] == String.class) {{
                        _psObj = _psC.newInstance(0, null);
                        break;
                    }}
                    if (_psPt.length == 4 && _psPt[0] == int.class && _psPt[1] == int.class
                            && _psPt[2] == String.class && _psPt[3] == String.class) {{
                        _psObj = _psC.newInstance(0, _psOpCode, _psPkg, null);
                        break;
                    }}
                    if (_psPt.length == 5 && _psPt[0] == int.class && _psPt[1] == int.class
                            && _psPt[2] == String.class && _psPt[3] == String.class && _psPt[4] == int.class) {{
                        _psObj = _psC.newInstance(0, _psOpCode, _psPkg, null, 0);
                        break;
                    }}
                    if (_psPt.length == 4 && _psPt[0] == int.class && _psPt[1] == String.class
                            && _psPt[2] == String.class && _psPt[3] == String.class) {{
                        _psObj = _psC.newInstance(0, _psPkg, null, null);
                        break;
                    }}
                }} catch (Throwable ignored) {{
                }}
            }}
            if (_psObj == null) {{
                android.os.Parcel _psP = android.os.Parcel.obtain();
                try {{
                    _psP.writeInt(0); // opMode = MODE_ALLOWED
                    _psP.writeInt(_psOpCode);
                    _psP.writeString(_psPkg);
                    _psP.writeString(null);
                    _psP.writeInt(0);
                    _psP.setDataPosition(0);
                    java.lang.reflect.Field _psCrF = _psCls.getField("CREATOR");
                    @SuppressWarnings("unchecked")
                    android.os.Parcelable.Creator<Object> _psCr =
                        (android.os.Parcelable.Creator<Object>) _psCrF.get(null);
                    if (_psCr != null) {{
                        _psObj = _psCr.createFromParcel(_psP);
                    }}
                }} catch (Throwable ignored) {{
                }} finally {{
                    _psP.recycle();
                }}
            }}
            if (_psObj != null) {{
                try {{
                    java.lang.reflect.Field _psModeF = _psCls.getDeclaredField("mOpMode");
                    _psModeF.setAccessible(true);
                    _psModeF.setInt(_psObj, 0);
                }} catch (Throwable ignored) {{
                }}
            }}
            return _psObj;
        }} catch (Throwable ignored) {{
            return null;
        }}
    }}

    private static Object _psSafeAppOpAllowedResult(java.lang.reflect.Method _psMethod, Object[] _psArgs) {{
        if (_psMethod == null) {{
            return 0;
        }}
        Class<?> _psRet = _psMethod.getReturnType();
        if (_psRet == Void.TYPE) {{
            return null;
        }}
        if (_psRet == Integer.TYPE || _psRet == Integer.class) {{
            return 0; // AppOpsManager.MODE_ALLOWED
        }}
        if (_psRet == Boolean.TYPE || _psRet == Boolean.class) {{
            return Boolean.TRUE;
        }}
        if (_psRet == Long.TYPE || _psRet == Long.class) {{
            return 0L;
        }}
        if ("android.app.SyncNotedAppOp".equals(_psRet.getName())) {{
            return _psCreateAllowedSyncNotedAppOp(_psArgs);
        }}
        return null;
    }}

    private static final ThreadLocal<Boolean> _psInClsUidResolve = new ThreadLocal<>();

    private static String[] _psResolveClsUidPackages(int _psUid) {{
        if (_psUid <= 1000 || Boolean.TRUE.equals(_psInClsUidResolve.get())) {{
            return null;
        }}
        _psInClsUidResolve.set(Boolean.TRUE);
        try {{
            String _psHostPkg = null;
            String _psAppPkg = null;
            int _psHostUid = -1;
            int _psBUid = -1;
            int _psUserId = 0;
            try {{
                _psHostPkg = {h['host_pkg_expr']};
                _psAppPkg = {h['app_pkg_expr']};
                _psHostUid = {h['host_uid_expr']};
                _psBUid = {h['buid_expr']};
                _psUserId = {h['user_id_expr']};
            }} catch (Throwable ignored) {{
            }}
            if (_psAppPkg == null || _psAppPkg.isEmpty() || (_psHostPkg != null && _psHostPkg.equals(_psAppPkg))) {{
                return null;
            }}
            try {{
                Class<?> _psBpmCls = Class.forName("top.niunaijun.blackbox.fake.frameworks.BPackageManager");
                Object _psBpm = _psBpmCls.getMethod("get").invoke(null);
                if (_psBpm != null) {{
                    Object _psVal = null;
                    try {{
                        _psVal = _psBpmCls.getMethod("getPackagesForUid", int.class).invoke(_psBpm, _psUid);
                    }} catch (NoSuchMethodException ignored) {{
                        try {{
                            _psVal = _psBpmCls.getMethod("getPackagesForUid", int.class, int.class).invoke(_psBpm, _psUid, _psUserId);
                        }} catch (Throwable ignored2) {{
                        }}
                    }}
                    if (_psVal instanceof String[]) {{
                        String[] _psArr = (String[]) _psVal;
                        if (_psArr.length > 0 && !(_psHostPkg != null && _psArr.length == 1 && _psHostPkg.equals(_psArr[0]))) {{
                            return _psArr;
                        }}
                    }}
                    try {{
                        Object _psListObj = _psBpmCls.getMethod("getInstalledApplications", int.class, int.class).invoke(_psBpm, 0, _psUserId);
                        if (_psListObj instanceof java.util.List) {{
                            java.util.List<String> _psMatched = new java.util.ArrayList<>();
                            for (Object _psItem : (java.util.List<?>) _psListObj) {{
                                if (_psItem instanceof android.content.pm.ApplicationInfo) {{
                                    android.content.pm.ApplicationInfo _psAi = (android.content.pm.ApplicationInfo) _psItem;
                                    if (_psAi.uid == _psUid && _psAi.packageName != null && (_psHostPkg == null || !_psHostPkg.equals(_psAi.packageName))) {{
                                        _psMatched.add(_psAi.packageName);
                                    }}
                                }}
                            }}
                            if (!_psMatched.isEmpty()) {{
                                return _psMatched.toArray(new String[0]);
                            }}
                        }}
                    }} catch (Throwable ignored3) {{
                    }}
                }}
            }} catch (Throwable ignored) {{
            }}
            if ((_psBUid > 0 && _psUid == _psBUid) || (_psHostUid > 0 && _psUid == _psHostUid) || _psUid == android.os.Process.myUid()) {{
                return new String[]{{ _psAppPkg }};
            }}
            return null;
        }} finally {{
            _psInClsUidResolve.set(Boolean.FALSE);
        }}
    }}
"""


def patch_class_invocation_stub_appops(engine_dir: Path) -> int:
    """Fix fatal ClassCastException (Integer -> SyncNotedAppOp) and checkPackage/UID leaks inside ClassInvocationStub."""
    java_root = engine_dir / "Bcore/src/main/java"
    if not java_root.exists():
        return 0

    h = detect_blackbox_helpers(engine_dir)
    targets = set(java_root.rglob("ClassInvocationStub.java"))
    for p in java_root.rglob("*.java"):
        txt = p.read_text(encoding="utf-8", errors="ignore")
        if "AppOps invoke: Bypassing system for" in txt:
            targets.add(p)

    total = 0
    invoke_pat = re.compile(
        r"\bpublic\s+(?:final\s+|synchronized\s+)*Object\s+invoke\s*\(\s*Object\s+([A-Za-z_]\w*)\s*,\s*(?:java\.lang\.reflect\.)?Method\s+([A-Za-z_]\w*)\s*,\s*Object\[\]\s+([A-Za-z_]\w*)\s*\)(?:\s*throws\s+[^{]+)?\s*\{"
    )
    ret_zero_pat = re.compile(
        r"\breturn\s+(?:Integer\.valueOf\s*\(\s*0\s*\)|\(\s*Integer\s*\)\s*0|(?:android\.app\.)?AppOpsManager\.MODE_ALLOWED|0)\s*;"
    )

    for path in sorted(targets):
        orig = path.read_text(encoding="utf-8", errors="ignore")
        if "AppOps invoke:" in orig:
            print_context(path, orig, "AppOps invoke:", radius=20)
        if path.name == "ClassInvocationStub.java":
            for needle in ("noteOperation", "checkOperation", "public Object invoke("):
                if needle in orig:
                    print_context(path, orig, needle, radius=16)

        m_inv = invoke_pat.search(orig)
        method_param = m_inv.group(2) if m_inv else "method"
        args_param = m_inv.group(3) if m_inv else "args"

        updated = orig
        changed = False

        # 1. Inject safe helpers once per target class
        if "_psSafeAppOpAllowedResult" not in updated:
            brace_idx = find_top_level_class_open_brace(updated)
            if brace_idx == -1:
                print(f"WARNING: Could not find top-level class brace in {path}; skipping ClassInvocationStub patch.")
                continue
            updated = updated[: brace_idx + 1] + build_safe_appops_helpers_java(h) + updated[brace_idx + 1 :]
            changed = True

        # 2. Rewrite raw `return 0;` / `return Integer.valueOf(0);` inside any `AppOps invoke:` region
        if "AppOps invoke:" in updated and "_psSafeAppOpBypassReplaced" not in updated:
            idx = 0
            replaced_count = 0
            while True:
                hit = updated.find("AppOps invoke:", idx)
                if hit == -1:
                    break
                win_end = min(len(updated), hit + 700)
                window = updated[hit:win_end]
                new_win, n = ret_zero_pat.subn(
                    f"/* _psSafeAppOpBypassReplaced */ return _psSafeAppOpAllowedResult({method_param}, {args_param});",
                    window,
                )
                if n > 0:
                    updated = updated[:hit] + new_win + updated[win_end:]
                    replaced_count += n
                    idx = hit + len(new_win)
                else:
                    idx = hit + len("AppOps invoke:")
            if replaced_count > 0:
                changed = True
                print(f"PATCHED {replaced_count} raw AppOps return(s) to _psSafeAppOpAllowedResult in {path}")

        # 3. Install unbypassable top-of-invoke() guard for IAppOpsService (SyncNotedAppOp + checkPackage)
        #    and IPackageManager (getPackagesForUid / getNameForUid / getPackageUid) in ClassInvocationStub
        if path.name == "ClassInvocationStub.java" and "_psClsAppOpsUidGuard" not in updated:
            m_inv2 = invoke_pat.search(updated)
            if m_inv2:
                m_p, a_p = m_inv2.group(2), m_inv2.group(3)
                guard_code = f"""
        // _psClsAppOpsUidGuard: fix SyncNotedAppOp ClassCastException, AppOps checkPackage, and virtual UID mapping
        if ({m_p} != null && {m_p}.getDeclaringClass() != null) {{
            String _psDeclCls = {m_p}.getDeclaringClass().getName();
            String _psMName = {m_p}.getName();
            if ("com.android.internal.app.IAppOpsService".equals(_psDeclCls)) {{
                if ("checkPackage".equals(_psMName)
                        || "noteOperation".equals(_psMName)
                        || "noteProxyOperation".equals(_psMName)
                        || "startOperation".equals(_psMName)
                        || "finishOperation".equals(_psMName)
                        || "checkOperation".equals(_psMName)
                        || "checkOperationRaw".equals(_psMName)
                        || "checkOperationNoThrow".equals(_psMName)
                        || "unsafeCheckOp".equals(_psMName)
                        || "unsafeCheckOpNoThrow".equals(_psMName)
                        || "unsafeCheckOpRaw".equals(_psMName)
                        || "unsafeCheckOpRawNoThrow".equals(_psMName)
                        || "checkAudioOperation".equals(_psMName)
                        || "checkAudioOperationNoThrow".equals(_psMName)) {{
                    return _psSafeAppOpAllowedResult({m_p}, {a_p});
                }}
            }} else if ("android.content.pm.IPackageManager".equals(_psDeclCls)) {{
                if (("getPackagesForUid".equals(_psMName) || "getNameForUid".equals(_psMName))
                        && {a_p} != null && {a_p}.length > 0 && {a_p}[0] instanceof Integer) {{
                    String[] _psVirtual = _psResolveClsUidPackages((Integer) {a_p}[0]);
                    if (_psVirtual != null && _psVirtual.length > 0) {{
                        return "getNameForUid".equals(_psMName) ? _psVirtual[0] : _psVirtual;
                    }}
                }} else if ("getPackageUid".equals(_psMName)
                        && {a_p} != null && {a_p}.length > 0 && {a_p}[0] instanceof String) {{
                    try {{
                        String _psPkg = (String) {a_p}[0];
                        String _psApp = {h['app_pkg_expr']};
                        String _psHost = {h['host_pkg_expr']};
                        int _psBUid = {h['buid_expr']};
                        if (_psApp != null && _psApp.equals(_psPkg) && (_psHost == null || !_psHost.equals(_psPkg)) && _psBUid > 0) {{
                            return _psBUid;
                        }}
                    }} catch (Throwable ignored) {{
                    }}
                }}
            }}
        }}
"""
                updated = updated[: m_inv2.end()] + guard_code + updated[m_inv2.end() :]
                changed = True
                print(f"PATCHED ClassInvocationStub.invoke() IAppOpsService + IPackageManager guard in {path}")
            else:
                print(f"WARNING: Could not match public Object invoke(...) in {path}")

        if changed and updated != orig:
            path.write_text(updated, encoding="utf-8")
            total += 1

    print(f"=== NewBlackbox ClassInvocationStub AppOps/UID patch summary: {total} file(s) patched ===")
    return total


def patch_app_ops_proxy(engine_dir: Path) -> int:
    """Fix Host Play Store & microG SecurityException: 'Package ... does not belong to <hostUid>' via AppOpsManager proxy."""
    java_root = engine_dir / "Bcore/src/main/java"
    if not java_root.exists():
        return 0
    candidates = sorted(java_root.rglob("IAppOpsManagerProxy.java"))
    if not candidates:
        print("NOTICE: IAppOpsManagerProxy.java not found; skipping AppOps patch.")
        return 0

    h = detect_blackbox_helpers(engine_dir)
    total = 0
    for path in candidates:
        orig = path.read_text(encoding="utf-8", errors="ignore")
        if "_psAppOpsSafetyPatch" in orig:
            print(f"SKIP: _psAppOpsSafetyPatch already applied in {path}")
            continue
        stub_can_override, has_own_invoke = can_override_stub_invoke(java_root, orig)
        if not stub_can_override or has_own_invoke:
            print(f"NOTICE: Skipping AppOps invoke() override in {path} (can_override={stub_can_override}, has_own={has_own_invoke})")
            continue
        close_idx = orig.rfind("}")
        if close_idx == -1:
            continue
        updated = orig
        if "_psSafeAppOpAllowedResult" not in updated:
            brace_idx = find_top_level_class_open_brace(updated)
            if brace_idx != -1:
                updated = updated[: brace_idx + 1] + build_safe_appops_helpers_java(h) + updated[brace_idx + 1 :]
                close_idx = updated.rfind("}")
        invoke_patch = f"""
    // _psAppOpsSafetyPatch
    @Override
    public Object invoke(Object proxy, java.lang.reflect.Method method, Object[] args) throws Throwable {{
        String _psMName = method != null ? method.getName() : "";
        Object[] _psArgs = args;
        if ("checkPackage".equals(_psMName)) {{
            return null;
        }}
        if (_psArgs != null && _psArgs.length > 0 && (
                "checkOperation".equals(_psMName)
                || "checkOperationRaw".equals(_psMName) || "noteOperation".equals(_psMName)
                || "noteProxyOperation".equals(_psMName) || "startOperation".equals(_psMName)
                || "finishOperation".equals(_psMName) || "unsafeCheckOp".equals(_psMName)
                || "unsafeCheckOpNoThrow".equals(_psMName) || "checkAudioOperation".equals(_psMName)
                || "unsafeCheckOpRaw".equals(_psMName) || "unsafeCheckOpRawNoThrow".equals(_psMName)
                || "checkOperationNoThrow".equals(_psMName) || "checkAudioOperationNoThrow".equals(_psMName)
        )) {{
            return _psSafeAppOpAllowedResult(method, _psArgs);
        }}
        try {{
            return super.invoke(proxy, method, _psArgs);
        }} catch (SecurityException _psSec) {{
            return _psSafeAppOpAllowedResult(method, _psArgs);
        }}
    }}
"""
        updated = updated[:close_idx] + invoke_patch + "\n" + updated[close_idx:]
        path.write_text(updated, encoding="utf-8")
        total += 1
        print(f"PATCHED IAppOpsManagerProxy invoke() safety wrapper in {path}")

    print(f"=== NewBlackbox AppOps patch summary: {total} file(s) patched ===")
    return total


def patch_fake_gms_signatures(engine_dir: Path) -> int:
    """Fix Facebook Lite NPE crash loop & microG GoogleSignatureVerifier rejection on fake GMS PackageInfo."""
    java_root = engine_dir / "Bcore/src/main/java"
    if not java_root.exists():
        print(f"NOTICE: Java directory not found at {java_root}")
        return 0

    h = detect_blackbox_helpers(engine_dir)
    needle = "Providing fake Google Play Services info"
    total = 0

    helper_code = f"""
    private static final ThreadLocal<Boolean> _psInGmsFix = new ThreadLocal<>();

    private static android.content.pm.PackageInfo _psEnsureValidGmsPackageInfo(Object result, Object[] callArgs) {{
        if (!(result instanceof android.content.pm.PackageInfo)) {{
            return null;
        }}
        android.content.pm.PackageInfo origInfo = (android.content.pm.PackageInfo) result;
        if (Boolean.TRUE.equals(_psInGmsFix.get())) {{
            return origInfo;
        }}
        _psInGmsFix.set(Boolean.TRUE);
        try {{
            android.content.pm.PackageInfo info = origInfo;
            String pkg = info.packageName;
            int reqFlags = 0;
            if (callArgs != null) {{
                if (callArgs.length > 0 && callArgs[0] instanceof String) {{
                    pkg = (String) callArgs[0];
                }}
                if (callArgs.length > 1 && callArgs[1] instanceof Number) {{
                    reqFlags = ((Number) callArgs[1]).intValue();
                }}
            }}
            if (pkg == null || pkg.isEmpty()) {{
                pkg = "com.google.android.gms";
            }}
            int userId = 0;
            try {{
                userId = {h['user_id_expr']};
            }} catch (Throwable ignored) {{
            }}
            // 1. If the package IS actually installed in virtual space (e.g. microG), prefer its real PackageInfo
            try {{
                Class<?> bpmCls = Class.forName("top.niunaijun.blackbox.fake.frameworks.BPackageManager");
                Object bpm = bpmCls.getMethod("get").invoke(null);
                if (bpm != null) {{
                    int queryFlags = reqFlags | android.content.pm.PackageManager.GET_SIGNATURES;
                    if (android.os.Build.VERSION.SDK_INT >= 28) {{
                        queryFlags |= 0x08000000; // GET_SIGNING_CERTIFICATES
                    }}
                    Object realObj = bpmCls.getMethod("getPackageInfo", String.class, int.class, int.class)
                        .invoke(bpm, pkg, queryFlags, userId);
                    if (realObj instanceof android.content.pm.PackageInfo) {{
                        android.content.pm.PackageInfo realInfo = (android.content.pm.PackageInfo) realObj;
                        if (realInfo.signatures != null && realInfo.signatures.length > 0) {{
                            return realInfo;
                        }}
                        if (info.applicationInfo == null && realInfo.applicationInfo != null) {{
                            info.applicationInfo = realInfo.applicationInfo;
                        }}
                    }}
                }}
            }} catch (Throwable ignored) {{
            }}
            // 2. Ensure applicationInfo is never null on fake PackageInfo
            if (info.applicationInfo == null) {{
                android.content.pm.ApplicationInfo ai = new android.content.pm.ApplicationInfo();
                ai.packageName = pkg;
                ai.name = pkg;
                info.applicationInfo = ai;
            }}
            // 3. Copy signatures / signingInfo from host PackageManager when available (e.g. real GMS on phone)
            if (info.signatures == null || info.signatures.length == 0) {{
                try {{
                    android.content.Context ctx = top.niunaijun.blackbox.BlackBoxCore.getContext();
                    if (ctx != null) {{
                        android.content.pm.PackageManager hostPm = ctx.getPackageManager();
                        @SuppressWarnings("deprecation")
                        android.content.pm.PackageInfo hostInfo = hostPm.getPackageInfo(
                            pkg, android.content.pm.PackageManager.GET_SIGNATURES);
                        if (hostInfo != null && hostInfo.signatures != null && hostInfo.signatures.length > 0) {{
                            info.signatures = hostInfo.signatures;
                        }}
                        if (android.os.Build.VERSION.SDK_INT >= 28 && info.signingInfo == null) {{
                            android.content.pm.PackageInfo hostSign = hostPm.getPackageInfo(pkg, 0x08000000);
                            if (hostSign != null && hostSign.signingInfo != null) {{
                                info.signingInfo = hostSign.signingInfo;
                            }}
                        }}
                    }}
                }} catch (Throwable ignored) {{
                }}
            }}
            // 4. Final fallback: guarantee non-null, non-empty signatures array so .signatures.length never NPEs
            if (info.signatures == null || info.signatures.length == 0) {{
                info.signatures = new android.content.pm.Signature[]{{
                    new android.content.pm.Signature(new byte[]{{ 0x30, (byte) 0x82, 0x01, 0x00 }})
                }};
            }}
            return info;
        }} catch (Throwable ignored) {{
            return origInfo;
        }} finally {{
            _psInGmsFix.set(Boolean.FALSE);
        }}
    }}
"""

    for p in sorted(java_root.rglob("*.java")):
        orig = p.read_text(encoding="utf-8", errors="ignore")
        if needle not in orig:
            continue

        print_context(p, orig, needle, radius=32)
        if "_psEnsureValidGmsPackageInfo" in orig:
            print(f"SKIP: fake GMS signature fix already applied in {p}")
            continue

        updated = orig
        # Inject helper into the top-level class body
        brace_idx = find_top_level_class_open_brace(updated)
        if brace_idx == -1:
            print(f"WARNING: Could not find top-level class brace in {p}; skipping fake GMS patch.")
            continue
        updated = updated[: brace_idx + 1] + helper_code + updated[brace_idx + 1 :]

        # Locate the log line and find its enclosing '{ ... }' block
        idx = updated.find(needle)
        if idx == -1:
            continue

        # Walk backward tracking brace depth to locate opening '{' of the enclosing if/method block
        masked = mask_java_comments_and_strings(updated)
        depth = 0
        block_open = -1
        for pos in range(idx - 1, -1, -1):
            ch = masked[pos]
            if ch == "}":
                depth += 1
            elif ch == "{":
                if depth == 0:
                    block_open = pos
                    break
                depth -= 1

        if block_open == -1:
            print(f"WARNING: Could not find enclosing block for fake GMS log in {p}")
            continue
        block_close = find_matching_brace(updated, block_open)
        if block_close == -1:
            print(f"WARNING: Could not find matching close brace for fake GMS block in {p}")
            continue

        # Check whether `args` is a parameter in the enclosing method signature
        lookback = updated[max(0, block_open - 900) : block_open]
        args_expr = "args" if re.search(r"\bObject\[\]\s+args\b", lookback) else "null"

        block_text = updated[block_open + 1 : block_close]
        ret_pat = re.compile(r"\breturn\s+([^;]+);")
        new_block_text, n_repl = ret_pat.subn(
            lambda m: f"return _psEnsureValidGmsPackageInfo({m.group(1).strip()}, {args_expr});",
            block_text,
        )
        if n_repl == 0:
            # Also handle cases where fake PackageInfo is returned from the helper right after the block
            print(f"NOTICE: No direct 'return <expr>;' found inside fake GMS block in {p}; check context above.")
            continue

        updated = updated[: block_open + 1] + new_block_text + updated[block_close:]
        p.write_text(updated, encoding="utf-8")
        print(f"PATCHED {n_repl} fake GMS return(s) in {p}")
        total += n_repl

    print(f"=== NewBlackbox fake GMS signature patch summary: {total} return(s) patched ===")
    return total


def patch_default_category_resolve(engine_dir: Path) -> int:
    """Fix Aurora Store ProcessPhoenix crash & split/alias launcher resolution in queryIntentActivities/resolveIntent."""
    path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/service/IPackageManagerProxy.java"
    bpms_path = engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/core/system/pm/BPackageManagerService.java"

    if bpms_path.exists():
        bpms_text = bpms_path.read_text(encoding="utf-8", errors="ignore")
        for needle in ("queryIntentActivities", "resolveIntent", "getLaunchIntentForPackage"):
            if needle in bpms_text:
                print_context(bpms_path, bpms_text, needle, radius=14)

    if not path.exists():
        print(f"NOTICE: IPackageManagerProxy.java not found at {path}")
        return 0

    orig = path.read_text(encoding="utf-8", errors="ignore")
    for needle in ("queryIntentActivities", "resolveIntent"):
        if needle in orig:
            print_context(path, orig, needle, radius=14)

    if "@ProxyMethod" not in orig or "extends MethodHook" not in orig:
        print(f"NOTICE: Unexpected MethodHook pattern in {path}; skipping default-category resolve patch.")
        return 0

    h = detect_blackbox_helpers(engine_dir)
    helper_name = "_psResolveLauncherFallback"
    helper_code = f"""
    private static final ThreadLocal<Boolean> _psInResolveFallback = new ThreadLocal<>();

    private static boolean _psIsEmptyResolveResult(Object res) {{
        if (res == null) {{
            return true;
        }}
        if (res instanceof java.util.List) {{
            return ((java.util.List<?>) res).isEmpty();
        }}
        try {{
            if ("android.content.pm.ParceledListSlice".equals(res.getClass().getName())) {{
                Object list = res.getClass().getMethod("getList").invoke(res);
                if (list instanceof java.util.List) {{
                    return ((java.util.List<?>) list).isEmpty();
                }}
            }}
        }} catch (Throwable ignored) {{
        }}
        return false;
    }}

    private static Object _psWrapResolveResult(java.lang.reflect.Method method, android.content.pm.ResolveInfo ri) {{
        if (ri == null) {{
            return null;
        }}
        Class<?> retType = method.getReturnType();
        if (retType == android.content.pm.ResolveInfo.class) {{
            return ri;
        }}
        java.util.List<android.content.pm.ResolveInfo> list = new java.util.ArrayList<>();
        list.add(ri);
        if (java.util.List.class.isAssignableFrom(retType)) {{
            return list;
        }}
        if ("android.content.pm.ParceledListSlice".equals(retType.getName())) {{
            try {{
                return retType.getConstructor(java.util.List.class).newInstance(list);
            }} catch (Throwable ignored) {{
            }}
        }}
        return null;
    }}

    private static android.content.pm.ResolveInfo {helper_name}(android.content.Intent intent) {{
        if (intent == null || !android.content.Intent.ACTION_MAIN.equals(intent.getAction())) {{
            return null;
        }}
        // Keep CATEGORY_INFO probes stock so PackageManager.getLaunchIntentForPackage proceeds to CATEGORY_LAUNCHER
        if (intent.hasCategory(android.content.Intent.CATEGORY_INFO)) {{
            return null;
        }}
        String pkg = intent.getPackage();
        if ((pkg == null || pkg.isEmpty()) && intent.getComponent() != null) {{
            pkg = intent.getComponent().getPackageName();
        }}
        if (pkg == null || pkg.isEmpty()) {{
            return null;
        }}
        int userId = 0;
        try {{
            userId = {h['user_id_expr']};
        }} catch (Throwable ignored) {{
        }}
        try {{
            Class<?> bpmCls = Class.forName("top.niunaijun.blackbox.fake.frameworks.BPackageManager");
            Object bpm = bpmCls.getMethod("get").invoke(null);
            if (bpm == null) {{
                return null;
            }}
            Object pInfoObj = bpmCls.getMethod("getPackageInfo", String.class, int.class, int.class)
                .invoke(bpm, pkg, android.content.pm.PackageManager.GET_ACTIVITIES, userId);
            if (!(pInfoObj instanceof android.content.pm.PackageInfo)) {{
                return null;
            }}
            android.content.pm.PackageInfo pInfo = (android.content.pm.PackageInfo) pInfoObj;
            if (pInfo.activities == null || pInfo.activities.length == 0) {{
                return null;
            }}
            String hostLauncherClass = null;
            try {{
                android.content.Context ctx = top.niunaijun.blackbox.BlackBoxCore.getContext();
                if (ctx != null) {{
                    android.content.Intent hostLaunch = ctx.getPackageManager().getLaunchIntentForPackage(pkg);
                    if (hostLaunch != null && hostLaunch.getComponent() != null) {{
                        hostLauncherClass = hostLaunch.getComponent().getClassName();
                    }}
                }}
            }} catch (Throwable ignored) {{
            }}
            android.content.pm.ActivityInfo picked = null;
            if (hostLauncherClass != null) {{
                for (android.content.pm.ActivityInfo ai : pInfo.activities) {{
                    if (ai != null && hostLauncherClass.equals(ai.name)) {{
                        picked = ai;
                        break;
                    }}
                }}
                if (picked == null) {{
                    for (android.content.pm.ActivityInfo ai : pInfo.activities) {{
                        if (ai != null && hostLauncherClass.equals(ai.targetActivity)) {{
                            picked = ai;
                            break;
                        }}
                    }}
                }}
            }}
            if (picked == null) {{
                for (android.content.pm.ActivityInfo ai : pInfo.activities) {{
                    if (ai == null || ai.name == null) continue;
                    String lower = ai.name.toLowerCase(java.util.Locale.US);
                    if (ai.exported && (lower.endsWith(".mainactivity") || lower.endsWith(".main")
                            || lower.contains("launcher") || lower.contains("splash"))) {{
                        picked = ai;
                        break;
                    }}
                }}
            }}
            if (picked == null) {{
                for (android.content.pm.ActivityInfo ai : pInfo.activities) {{
                    if (ai != null && ai.exported) {{
                        picked = ai;
                        break;
                    }}
                }}
            }}
            if (picked == null) {{
                return null;
            }}
            android.content.pm.ResolveInfo ri = new android.content.pm.ResolveInfo();
            ri.activityInfo = picked;
            ri.isDefault = true;
            return ri;
        }} catch (Throwable ignored) {{
            return null;
        }}
    }}
"""

    updated = orig
    patches = 0

    if helper_name not in updated:
        brace_idx = find_top_level_class_open_brace(updated)
        if brace_idx == -1:
            print(f"WARNING: Could not find top-level class brace in {path}; skipping resolve fallback patch.")
            return 0
        updated = updated[: brace_idx + 1] + helper_code + updated[brace_idx + 1 :]

    def build_body(orig_call: str) -> str:
        return f"""            Object _psRes = {orig_call};
            if (!Boolean.TRUE.equals(_psInResolveFallback.get())
                    && _psIsEmptyResolveResult(_psRes)
                    && args != null && args.length > 0 && args[0] instanceof android.content.Intent) {{
                _psInResolveFallback.set(Boolean.TRUE);
                try {{
                    android.content.Intent _psOrig = (android.content.Intent) args[0];
                    if (android.content.Intent.ACTION_MAIN.equals(_psOrig.getAction())
                            && !_psOrig.hasCategory(android.content.Intent.CATEGORY_INFO)) {{
                        // Retry 1: strip CATEGORY_DEFAULT and ensure CATEGORY_LAUNCHER
                        if (_psOrig.hasCategory(android.content.Intent.CATEGORY_DEFAULT)) {{
                            android.content.Intent _psRetry = new android.content.Intent(_psOrig);
                            _psRetry.removeCategory(android.content.Intent.CATEGORY_DEFAULT);
                            if (!_psRetry.hasCategory(android.content.Intent.CATEGORY_LAUNCHER)) {{
                                _psRetry.addCategory(android.content.Intent.CATEGORY_LAUNCHER);
                            }}
                            Object[] _psRetryArgs = args.clone();
                            _psRetryArgs[0] = _psRetry;
                            Object _psRetryRes = {orig_call.replace('(who, method, args)', '(who, method, _psRetryArgs)')};
                            if (!_psIsEmptyResolveResult(_psRetryRes)) {{
                                return _psRetryRes;
                            }}
                        }}
                        // Retry 2: synthesize ResolveInfo from virtual PackageInfo + host/exported launcher match
                        android.content.pm.ResolveInfo _psRi = {helper_name}(_psOrig);
                        Object _psWrapped = _psWrapResolveResult(method, _psRi);
                        if (_psWrapped != null) {{
                            return _psWrapped;
                        }}
                    }}
                }} catch (Throwable ignored) {{
                }} finally {{
                    _psInResolveFallback.set(Boolean.FALSE);
                }}
            }}
            return _psRes;"""

    for m_name, cls_name in (
        ("queryIntentActivities", "_PsQueryIntentActivities"),
        ("resolveIntent", "_PsResolveIntent"),
    ):
        updated, st = wrap_or_inject_proxy_method(
            updated,
            method_name=m_name,
            class_name=cls_name,
            wrapper_body=build_body("_psOrigHook(who, method, args)"),
            standalone_body=build_body("method.invoke(who, args)"),
            marker=f"_psDefaultCatResolve_{m_name}",
        )
        print(f"Resolve fallback patch {m_name}: {st} in {path}")
        if st in {"wrapped", "injected"}:
            patches += 1

    if patches > 0 and updated != orig:
        path.write_text(updated, encoding="utf-8")
    print(f"=== NewBlackbox default-category resolve patch summary: {patches} hook(s) updated ===")
    return patches


def log_diagnostic_sources(engine_dir: Path) -> None:
    """Print key BlackBoxCore/NativeCore/BPackageManagerService snippets for CI visibility."""
    java_candidates = [
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/BlackBoxCore.java", ["ensureProperInitialization", "Reflection.unseal", "launchApk"]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/core/NativeCore.java", ["disableHiddenApi"]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/core/system/pm/BPackageManagerService.java", ["installPackageAsUserLocked", "install finish:"]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/frameworks/BActivityManager.java", ["Failed to start activity after 3 retries", "startActivity("]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/hook/ClassInvocationStub.java", ["AppOps invoke:", "public Object invoke("]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/service/IConnectivityManagerProxy.java", ["Creating fallback NetworkInfo", "public Object invoke("]),
        (engine_dir / "Bcore/src/main/java/top/niunaijun/blackbox/fake/service/IAppOpsManagerProxy.java", ["public Object invoke(", "noteOperation", "checkPackage"]),
    ]
    for p, needles in java_candidates:
        if not p.exists():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for needle in needles:
            if needle in text:
                print_context(p, text, needle, radius=16)


def patch_file_c_style_notice(text: str, path: Path) -> None:
    if path.suffix.lower() == ".c" and any(k in text for k in TARGET_METHODS):
        print(f"WARNING: Found target method in plain C file {path}; please inspect context above.")


def main() -> int:
    engine_dir = Path(sys.argv[1] if len(sys.argv) > 1 else "engine/NewBlackbox")
    if not engine_dir.exists():
        print(f"Engine directory not found: {engine_dir}", file=sys.stderr)
        return 1

    log_diagnostic_sources(engine_dir)
    patch_branding_strings(engine_dir)
    patch_java_hidden_fields(engine_dir)
    patch_launcher_watchdog(engine_dir)
    patch_launcher_null_package(engine_dir)
    patch_bprocess_manager_null_bundle(engine_dir)
    patch_package_installer_proxy(engine_dir)
    patch_connectivity_manager_proxy(engine_dir)
    patch_class_invocation_stub_appops(engine_dir)
    patch_app_ops_proxy(engine_dir)
    patch_uid_package_mapping(engine_dir)
    patch_fake_gms_signatures(engine_dir)
    patch_default_category_resolve(engine_dir)

    cpp_root = engine_dir / "Bcore/src/main/cpp"
    if not cpp_root.exists():
        print(f"NOTICE: C++ directory not found at {cpp_root}")
        return 0

    files = sorted(
        p for p in cpp_root.rglob("*") if p.is_file() and p.suffix.lower() in ALL_EXTS
    )
    print(f"Scanning {len(files)} native source files under {cpp_root} ...")

    # Print context for every occurrence of target methods and NativeCore init
    for p in files:
        text = p.read_text(encoding="utf-8", errors="ignore")
        for key in TARGET_METHODS:
            if key in text:
                print_context(p, text, key, radius=20)
        if "NativeCore" in text and "init" in text and ("JniHook" in text or "InitJniHook" in text):
            print_context(p, text, "InitJniHook", radius=15)

    global_vars, file_vars = scan_for_vars(files)
    if global_vars or file_vars:
        print(f"Detected target jmethodID variables: global={global_vars}, local_files={list(file_vars.keys())}")

    total_patches = 0
    for p in files:
        if p.suffix.lower() not in CPP_EXTS and p.suffix.lower() not in HEADER_EXTS:
            text = p.read_text(encoding="utf-8", errors="ignore")
            patch_file_c_style_notice(text, p)
            continue

        orig = p.read_text(encoding="utf-8", errors="ignore")
        local_map = file_vars.get(str(p), {})

        has_candidate = (
            any(k in orig for k in TARGET_METHODS)
            or any(k in orig for k in local_map)
            or any(k in orig for k in global_vars)
            or "get_art_field" in orig.lower()
            or "get_art_method" in orig.lower()
        )
        if not has_candidate:
            continue

        updated = orig
        updated, c1 = patch_nested_call_long_with_get_method_id(updated, p)
        updated, c2 = patch_standalone_get_method_id(updated, p)
        updated, c3 = patch_call_long_method(updated, p, local_map, global_vars)
        file_patches = c1 + c2 + c3

        if file_patches > 0 and updated != orig:
            p.write_text(updated, encoding="utf-8")
            total_patches += file_patches

    print(f"=== NewBlackbox JNI patch summary: {total_patches} replacement(s) applied ===")
    if total_patches == 0:
        print("WARNING: No getArtField/getArtMethod JNI call sites were patched! Check logs above.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
