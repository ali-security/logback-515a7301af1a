#!/usr/bin/env python3
"""Print a compact surefire summary for every module plus one line per skipped
test with its reason (surefire's skip message, else the @Disabled / assume
statement found in the test source). Added by the sealed build so the CI log
ends with the pass count and the reason for every skip."""
import glob
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODULES = ["logback-core", "logback-core-blackbox", "logback-classic",
           "logback-classic-blackbox", "logback-access", "logback-examples"]
SUMMARY_RE = re.compile(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)")


def find_source(module, cls):
    rel = cls.split("$")[0].replace(".", "/") + ".java"
    path = os.path.join(ROOT, module, "src", "test", "java", rel)
    return path if os.path.exists(path) else None


def source_reason(module, cls, method):
    path = find_source(module, cls)
    if not path:
        return None
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.read().splitlines()
    # method-level @Disabled / assume
    if method:
        for i, line in enumerate(lines):
            if re.search(r"\b" + re.escape(method) + r"\s*\(", line) and "void" in line:
                for j in range(max(0, i - 6), i):
                    if "@Disabled" in lines[j]:
                        return "source: " + " ".join(l.strip() for l in lines[j:i] if l.strip().startswith(("@Disabled", "//")))
                for j in range(i, min(len(lines), i + 25)):
                    if re.search(r"assume[A-Z]\w*\s*\(", lines[j]):
                        return "source: " + lines[j].strip()
                    if lines[j].strip() == "}" and j > i:
                        break
    # class-level @Disabled
    for i, line in enumerate(lines):
        if re.match(r"\s*(public\s+)?(abstract\s+)?class\s", line):
            for j in range(max(0, i - 6), i):
                if "@Disabled" in lines[j]:
                    return "source (class): " + lines[j].strip()
            break
    for line in lines:
        if re.search(r"assume[A-Z]\w*\s*\(", line) or "@Disabled" in line:
            return "source: " + line.strip()
    return None


def main():
    total = [0, 0, 0, 0]
    skip_lines = []
    for module in MODULES:
        rdir = os.path.join(ROOT, module, "target", "surefire-reports")
        xmls = sorted(glob.glob(os.path.join(rdir, "TEST-*.xml")))
        mod = [0, 0, 0, 0]
        if xmls:
            for x in xmls:
                try:
                    root = ET.parse(x).getroot()
                except ET.ParseError:
                    continue
                suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
                for s in suites:
                    for case in s.findall("testcase"):
                        mod[0] += 1
                        if case.find("failure") is not None:
                            mod[1] += 1
                        elif case.find("error") is not None:
                            mod[2] += 1
                        else:
                            sk = case.find("skipped")
                            if sk is not None:
                                mod[3] += 1
                                cls = case.get("classname") or s.get("name")
                                meth = (case.get("name") or "").split("(")[0].split("[")[0]
                                msg = (sk.get("message") or "").strip()
                                reason = source_reason(module, cls, meth) or ("surefire: " + msg if msg else "no reason found")
                                skip_lines.append("SKIP %s %s#%s -- %s" % (module, cls, meth, reason[:200]))
        else:
            for t in sorted(glob.glob(os.path.join(rdir, "*.txt"))):
                with open(t, encoding="utf-8", errors="replace") as fh:
                    m = SUMMARY_RE.search(fh.read())
                if not m:
                    continue
                vals = [int(v) for v in m.groups()]
                for k in range(4):
                    mod[k] += vals[k]
            if mod[3]:
                # No per-test XML (disableXmlReport): surefire's txt reports do not
                # name the skipped tests, so list the @Disabled annotations in this
                # module's test sources, which are what JUnit skips.
                skip_lines.append("SKIP %s: %d skipped (module sets disableXmlReport); upstream @Disabled in its test sources:"
                                  % (module, mod[3]))
                with open(os.path.join(ROOT, module, "pom.xml"), encoding="utf-8") as fh:
                    pom = fh.read()
                for src in sorted(glob.glob(os.path.join(ROOT, module, "src", "test", "java", "**", "*.java"), recursive=True)):
                    if "/" + os.path.basename(src) + "</exclude>" in pom:
                        continue  # never run: listed in the module's surefire <excludes>
                    with open(src, encoding="utf-8", errors="replace") as fh:
                        lines = fh.read().splitlines()
                    cls =os.path.relpath(src, os.path.join(ROOT, module, "src", "test", "java"))[:-5].replace(os.sep, ".")
                    for i, line in enumerate(lines):
                        if line.strip().startswith("@Disabled"):
                            target = next((l.strip() for l in lines[i + 1:i + 6] if re.search(r"\b(class|void)\b", l)), "")
                            kind = "class" if " class " in " " + target else "method"
                            skip_lines.append("SKIP %s %s (%s-level %s) -- %s"
                                              % (module, cls, kind, target[:80], line.strip()[:120]))
        if mod[0]:
            passed = mod[0] - mod[1] - mod[2] - mod[3]
            print("MODULE %-26s run=%d passed=%d failures=%d errors=%d skipped=%d"
                  % (module, mod[0], passed, mod[1], mod[2], mod[3]))
        for k in range(4):
            total[k] += mod[k]
    print("Note: logback-classic-blackbox may run classes in several surefire executions; "
          "its tests and skips are counted once per execution, as in the Maven summaries.")
    for line in skip_lines:
        print(line)
    excl = os.environ.get("SEAL_SUREFIRE_EXCLUDES", "").partition("=")[2]
    if excl and os.path.exists(excl):
        with open(excl, encoding="utf-8") as fh:
            for entry in filter(None, (l.strip() for l in fh)):
                print("EXCLUDED on this leg only: %s -- loopback-socket timing test that hangs/times out on "
                      "macOS runners; runs on Linux, Windows and Travis legs" % entry)
    passed = total[0] - total[1] - total[2] - total[3]
    print("TOTAL tests run=%d passed=%d failures=%d errors=%d skipped=%d"
          % (total[0], passed, total[1], total[2], total[3]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
