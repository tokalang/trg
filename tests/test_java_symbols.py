#!/usr/bin/env python3
"""
Qualification tests for First-Class Java Language Support (Test 190).
Covers:
1. Built-in `-t java` / `--type-list` alphabetical registration.
2. Java types: class (public/sealed/non-sealed/abstract/final/nested), interface, enum, record, @interface (classified as interface, not snapped onto next symbol).
3. Java methods & constructors: generic return types, method generics <T>, array returns, @Override & multi-line annotations, annotation defaults, single-line & multi-line interface/abstract prototypes (observed_close / [VERIFIED]), multi-line params with @Anno({A, B}), Allman-style top-level class.
4. False-positive & integrity defenses: enum multi-line constants & constants with anonymous class bodies do NOT masquerade as constructors and do NOT degrade parser_integrity; field constants, lambdas, anonymous classes, control flow, synchronized(lock), Javadoc, and text blocks (triple double quotes + triple single quotes) do NOT leak symbols.
5. Disambiguation & precision hydration: bare `--symbol ClassName` selects class directly even when constructors exist; `ClassName::ClassName` selects constructor(s); overloaded methods route cleanly; missing symbol reports `DEFINITELY_NOT_FOUND`.
6. Workflow features: `--block` on multi-line signature, `--fold` (`synchronized` / `do`), `--focus`, `--scope`, `--def-first`, `--code-only`, and MCP `trg_symbols` / `trg_view` parity.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile

TRG_BIN = os.environ.get("TRG_BIN")
if not TRG_BIN:
    candidate_debug = pathlib.Path(__file__).resolve().parent.parent / "target" / "debug" / "trg"
    candidate_rel = pathlib.Path(__file__).resolve().parent.parent / "target" / "trg"
    if candidate_debug.exists():
        TRG_BIN = str(candidate_debug)
    elif candidate_rel.exists():
        TRG_BIN = str(candidate_rel)
    else:
        TRG_BIN = "trg"


def run_trg(args, cwd=None):
    return subprocess.run([TRG_BIN] + args, capture_output=True, text=True, cwd=cwd)


def mcp_session():
    proc = subprocess.Popen(
        [TRG_BIN, "--mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    def call(method, params, req_id):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    call(
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "java-test", "version": "1.0"},
        },
        1,
    )
    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    proc.stdin.flush()
    return proc, call


def test_file_type_registration_and_filter():
    r_list = run_trg(["--type-list"])
    assert r_list.returncode == 0, r_list.stderr
    type_lines = [l.strip() for l in r_list.stdout.splitlines() if l.strip()]
    type_names = [l.split(":")[0] for l in type_lines]
    assert "java" in type_names, f"java missing in --type-list: {type_lines}"
    assert type_names == sorted(type_names), f"Types not sorted alphabetically: {type_names}"
    assert "java: *.java" in r_list.stdout

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        (tmp / "App.java").write_text("public class App {}\n")
        (tmp / "Other.py").write_text("def App(): pass\n")
        r_filter = run_trg(["-t", "java", "-l", "App", str(tmp)])
        assert r_filter.returncode == 0, r_filter.stderr
        matched = [l.strip() for l in r_filter.stdout.splitlines() if l.strip()]
        assert len(matched) == 1 and matched[0].endswith("App.java"), f"Unexpected -t java output: {matched}"


def test_java_types_methods_annotations_and_multiline_signatures():
    java_code = """package com.example.service;

import java.util.List;
import java.util.Map;

@interface Tag {}
public class AfterTag {
    private static final String PREFIX = "x";

    @RequestMapping(
        value = "/users",
        method = {GET, POST}
    )
    public java.util.Optional<String> findUser(
        @RequestParam(name = "q")
        @Anno(values = {A, B})
        String query
    ) throws IllegalStateException {
        if (query == null) {
            return java.util.Optional.empty();
        }
        return java.util.Optional.of(PREFIX + query);
    }

    public static <T extends Comparable<T>> List<T> sortItems(List<T> items) {
        return items;
    }

    public String [] splitNames(String raw) {
        return raw.split(",");
    }
}

public sealed interface Repository permits InMemoryRepo {
    void save(String item);
    List<String> findMany(
        String query,
        int limit
    );
    default void ping() {
        System.out.println("pong");
    }
}

public non-sealed class InMemoryRepo implements Repository {
    @Override
    public void save(String item) {}
}

public record Point(int x, int y) {
    public int norm() {
        return x * x + y * y;
    }
}

public @interface Role {
    String value() default "user";
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        f = tmp / "AfterTag.java"
        f.write_text(java_code)

        # CLI symbols --json
        r_sym = run_trg(["symbols", str(f), "--json"])
        assert r_sym.returncode == 0, r_sym.stderr
        syms = json.loads(r_sym.stdout)
        by_key = {(s["scope"], s["name"]): s for s in syms}

        # @interface Tag must be kind 'interface' and NOT snapped into AfterTag range_start
        assert ("", "Tag") in by_key
        assert by_key[("", "Tag")]["kind"] == "interface"
        assert by_key[("", "Tag")]["range"] == [6, 6]

        assert ("", "AfterTag") in by_key
        assert by_key[("", "AfterTag")]["kind"] == "class"
        assert by_key[("", "AfterTag")]["range"][0] == 7, f"@interface Tag leaked into AfterTag start: {by_key[('', 'AfterTag')]}"
        assert by_key[("", "AfterTag")]["range"][1] == 32

        # Multi-line @RequestMapping snapped cleanly and @Anno({A, B}) does NOT prematurely pop findUser
        assert ("AfterTag", "findUser") in by_key
        find_user = by_key[("AfterTag", "findUser")]
        assert find_user["kind"] == "method"
        assert find_user["range"] == [10, 23], f"Expected [10, 23], got {find_user}"

        assert ("AfterTag", "sortItems") in by_key
        assert by_key[("AfterTag", "sortItems")]["kind"] == "method"
        assert by_key[("AfterTag", "sortItems")]["range"] == [25, 27]

        assert ("AfterTag", "splitNames") in by_key
        assert by_key[("AfterTag", "splitNames")]["kind"] == "method"
        assert by_key[("AfterTag", "splitNames")]["range"] == [29, 31]

        # Interface & single-line / multi-line abstract methods
        assert ("", "Repository") in by_key
        assert by_key[("", "Repository")]["kind"] == "interface"
        assert ("Repository", "save") in by_key
        assert by_key[("Repository", "save")]["range"] == [35, 35]
        assert ("Repository", "findMany") in by_key
        assert by_key[("Repository", "findMany")]["range"] == [36, 39], f"Multi-line abstract method range wrong: {by_key[('Repository', 'findMany')]}"
        assert ("Repository", "ping") in by_key
        assert by_key[("Repository", "ping")]["range"] == [40, 42]

        # Record & @interface element default
        assert ("", "Point") in by_key
        assert by_key[("", "Point")]["kind"] == "record"
        assert ("Point", "norm") in by_key
        assert ("", "Role") in by_key
        assert by_key[("", "Role")]["kind"] == "interface"
        assert ("Role", "value") in by_key
        assert by_key[("Role", "value")]["range"] == [57, 57]

        # Text symbols tree: interface single-line & multi-line methods must be [VERIFIED], never [HEURISTIC]
        r_txt = run_trg(["symbols", str(f)])
        assert r_txt.returncode == 0, r_txt.stderr
        assert "Repository::save [VERIFIED]" in r_txt.stdout, r_txt.stdout
        assert "Repository::findMany [VERIFIED]" in r_txt.stdout, r_txt.stdout
        assert "InMemoryRepo::save [VERIFIED]" in r_txt.stdout, r_txt.stdout
        assert "[HEURISTIC]" not in r_txt.stdout, r_txt.stdout

        # MCP trg_symbols & trg_view schema parity (range_reliability == observed_close)
        proc, call = mcp_session()
        try:
            r_mcp_sym = call("tools/call", {"name": "trg_symbols", "arguments": {"path": str(f), "format": "json"}}, 2)
            sc = r_mcp_sym["result"]["structuredContent"]
            assert sc["parser_integrity"] == "verified", sc

            r_mcp_view = call(
                "tools/call",
                {"name": "trg_view", "arguments": {"path": str(f), "symbol": "Repository::findMany", "format": "json"}},
                3,
            )
            vc = r_mcp_view["result"]["structuredContent"]
            assert vc["selection_status"] == "found", vc
            assert vc["symbol"]["range_reliability"] == "observed_close", vc
            assert vc["symbol"]["range_start"] == 36 and vc["symbol"]["range_end"] == 39, vc
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)


def test_enum_constants_and_false_positive_defenses():
    java_code = """package com.example.defense;

/**
 * Fake docs inside Javadoc:
 * public class FakeJavadocClass {
 *     public void fakeJavadocMethod() {}
 * }
 */
public enum Status {
    ACTIVE(
        1,
        "active"
    ),
    PLUS("+") {
        public int apply(int a) {
            return a + 1;
        }
    };

    private final int code;
    private static final Object LOCK = new Object();

    private Status(int code) {
        this.code = code;
    }

    Status() {
        this.code = 0;
    }

    static {
        System.out.println("init");
    }

    public void checkBehavior(boolean flag) {
        String sample = \"\"\"
            public class FakeTextBlockClass {
                public void fakeTextBlockMethod() {}
            }
            ''' not a triple single quote text block
            \"\"\";
        Runnable r = new Runnable() {
            public void run() {}
        };
        java.util.function.Function<Integer, Integer> fn = (x) -> x + 1;
        if (flag) {
            System.out.println(sample);
        } else {
            System.out.println("none");
        }
        synchronized (LOCK) {
            try {
                for (int i = 0; i < 2; i++) {
                    fn.apply(i);
                }
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        }
    }
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        f = tmp / "Status.java"
        f.write_text(java_code)

        # Must remain verified (enum multi-line constants must NOT corrupt open_stack!)
        proc, call = mcp_session()
        try:
            r_mcp = call("tools/call", {"name": "trg_symbols", "arguments": {"path": str(f), "format": "json"}}, 2)
            sc = r_mcp["result"]["structuredContent"]
            assert sc["parser_integrity"] == "verified", f"Expected verified parser_integrity, got: {sc}"
            names = [s["name"] for s in sc["symbols"]]
            assert "ACTIVE" not in names, f"Enum constant ACTIVE misclassified: {sc['symbols']}"
            assert "PLUS" not in names, f"Enum constant PLUS misclassified: {sc['symbols']}"
            assert "FakeJavadocClass" not in names
            assert "fakeJavadocMethod" not in names
            assert "FakeTextBlockClass" not in names
            assert "fakeTextBlockMethod" not in names
            assert "LOCK" not in names
            assert "if" not in names
            assert "synchronized" not in names
            assert "run" not in names, f"Anonymous Runnable.run leaked: {sc['symbols']}"
            assert "apply" not in names, f"Enum constant anonymous PLUS.apply leaked: {sc['symbols']}"

            ctors = [s for s in sc["symbols"] if s["kind"] == "constructor"]
            assert len(ctors) == 2, f"Expected 2 Status constructors, got: {ctors}"
            assert all(c["name"] == "Status" and c["scope"] == "Status" for c in ctors), ctors
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)

        # DEFINITELY_NOT_FOUND must succeed cleanly on this verified enum file
        r_missing = run_trg(["view", str(f), "--symbol", "doesNotExist"])
        assert r_missing.returncode == 1
        assert "[status: DEFINITELY_NOT_FOUND," in r_missing.stderr, r_missing.stderr
        assert "parse_integrity: 100%]" in r_missing.stderr, r_missing.stderr


def test_disambiguation_and_allman_class():
    java_code = """public class UserService
{
    private final String name;

    public UserService() {
        this("default");
    }

    public UserService(String name) {
        this.name = name;
    }

    public void save(String item) {
        System.out.println(item);
    }

    public void save(java.util.List<String> items) {
        System.out.println(items.size());
    }

    public static class NestedHelper {
        public void assist() {}
    }
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        f = tmp / "UserService.java"
        f.write_text(java_code)

        # 1. Bare `--symbol UserService` MUST directly return class UserService despite constructors!
        r_bare = run_trg(["view", str(f), "--symbol", "UserService"])
        assert r_bare.returncode == 0, f"Bare class view failed: {r_bare.stderr}\n{r_bare.stdout}"
        assert "[symbol: UserService, lines: L1-L24]" in r_bare.stdout, r_bare.stdout
        assert "Multiple candidates found" not in r_bare.stdout

        # 2. `--symbol UserService::UserService` selects constructor(s) with :line --block routing
        r_ctor = run_trg(["view", str(f), "--symbol", "UserService::UserService"])
        assert r_ctor.returncode == 2
        assert "Multiple candidates found for symbol 'UserService'" in r_ctor.stderr
        assert ":5 --block" in r_ctor.stderr
        assert ":9 --block" in r_ctor.stderr

        # 3. Overloaded methods `save` list :line --block routes
        r_over = run_trg(["view", str(f), "--symbol", "save"])
        assert r_over.returncode == 2
        assert "Multiple candidates found for symbol 'save'" in r_over.stderr
        assert ":13 --block" in r_over.stderr
        assert ":17 --block" in r_over.stderr

        # 4. Nested class & method
        r_nested = run_trg(["view", str(f), "--symbol", "NestedHelper::assist"])
        assert r_nested.returncode == 0, r_nested.stderr
        assert "[symbol: assist, scope: NestedHelper, lines: L22-L22]" in r_nested.stdout

        # 5. `--scope` on Allman top-level class
        r_scope = run_trg(["-n", "--scope", "this.name = name", str(f)])
        assert r_scope.returncode == 0, r_scope.stderr
        assert "[UserService 9-11; confirmed]" in r_scope.stdout, r_scope.stdout
        r_cls_scope = run_trg(["-n", "--scope", "private final String name;", str(f)])
        assert r_cls_scope.returncode == 0, r_cls_scope.stderr
        assert "[UserService 1-24; confirmed]" in r_cls_scope.stdout, r_cls_scope.stdout

        # 6. `--group-by-scope` uses ScopeTracker breadcrumbs
        r_grp = run_trg(["-n", "--group-by-scope", "this.name = name", str(f)])
        assert r_grp.returncode == 0, r_grp.stderr
        assert "public UserService()" in r_grp.stdout, r_grp.stdout


def test_block_fold_focus_def_first_and_code_only():
    java_code = """public class Pipeline {
    @Audit("pipeline")
    public int executePipeline(
        @Anno({A, B})
        int limit,
        boolean strict
    ) {
        int sum = 0;
        synchronized (this) {
            int step = 1;
            sum += step;
        }
        do {
            sum += 1;
        } while (sum < limit);
        if (strict) {
            int extra = 5;
            return sum + extra;
        }
        return sum;
    }

    public int runCaller() {
        String doc = \"\"\"
            executePipeline("inside text block");
            \"\"\";
        // executePipeline comment call
        return executePipeline(3, true);
    }
}
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        f = tmp / "Pipeline.java"
        f.write_text(java_code)

        # 1. `--block` on a body line inside multi-line signature with @Anno({A, B})
        r_blk = run_trg(["view", f"{f}:8", "--block", "--no-hints"])
        assert r_blk.returncode == 0, r_blk.stderr
        assert '@Audit("pipeline")' in r_blk.stdout, r_blk.stdout
        assert "public int executePipeline(" in r_blk.stdout, r_blk.stdout
        assert "return sum;" in r_blk.stdout, r_blk.stdout

        # 2. `--fold` preserves synchronized and do...while control flow and folds body lines
        r_fold = run_trg(["view", str(f), "--symbol", "executePipeline", "--fold"])
        assert r_fold.returncode == 0, r_fold.stderr
        assert "[status: FOLDED," in r_fold.stdout, r_fold.stdout
        assert "synchronized (this) {" in r_fold.stdout, r_fold.stdout
        assert "do {" in r_fold.stdout, r_fold.stdout
        assert "while (sum < limit);" in r_fold.stdout, r_fold.stdout
        assert "[... folded:" in r_fold.stdout, r_fold.stdout

        # 3. `--focus` centers around target with signature anchor
        r_focus = run_trg(["view", str(f), "--symbol", "executePipeline", "--focus", "return sum + extra", "-C", "1"])
        assert r_focus.returncode == 0, r_focus.stderr
        assert "[status: FOCUSED_VIEW]" in r_focus.stdout, r_focus.stdout
        assert "3-    public int executePipeline(" in r_focus.stdout or "2-    @Audit(\"pipeline\")" in r_focus.stdout, r_focus.stdout
        assert "18:            return sum + extra;" in r_focus.stdout, r_focus.stdout

        # 4. `--def-first` ranks method definition (line 3) before call site (line 28)
        r_def = run_trg(["-n", "--def-first", "executePipeline", str(f)])
        assert r_def.returncode == 0, r_def.stderr
        lines = [l for l in r_def.stdout.splitlines() if "executePipeline" in l]
        assert len(lines) >= 2, lines
        assert lines[0].startswith("3:"), f"Expected definition line 3 first, got: {lines}"

        # 5. `--code-only` skips text block & comment matches, matches code only
        r_code = run_trg(["-n", "--code-only", "executePipeline", str(f)])
        assert r_code.returncode == 0, r_code.stderr
        code_lines = [l for l in r_code.stdout.splitlines() if "executePipeline" in l]
        assert len(code_lines) == 2, f"Expected exactly 2 code-only matches (def + call), got: {code_lines}"
        assert code_lines[0].startswith("3:") and code_lines[1].startswith("28:"), code_lines

        # 6. `--scope` across multi-line signature with @Anno({A, B})
        r_scope = run_trg(["-n", "--scope", "int step = 1;", str(f)])
        assert r_scope.returncode == 0, r_scope.stderr
        assert "[executePipeline 2-21; confirmed]" in r_scope.stdout, r_scope.stdout

        # 7. `--group-by-scope` across multi-line signature with @Anno({A, B})
        r_grp = run_trg(["-n", "--group-by-scope", "int step = 1;", str(f)])
        assert r_grp.returncode == 0, r_grp.stderr
        assert "public int executePipeline()" in r_grp.stdout, r_grp.stdout


def test_multiline_empty_braces_and_header_block_view():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)

        # 1. Multiline signature closing on same line `) {}`
        noop = tmp / "Noop.java"
        noop.write_text("""public class Noop {
    public void emptyMultiline(
        int x
    ) {}
}
""")
        r_sym = run_trg(["symbols", str(noop)])
        assert r_sym.returncode == 0, r_sym.stderr
        assert "Noop::emptyMultiline [VERIFIED]" in r_sym.stdout, r_sym.stdout
        assert "2:4" in r_sym.stdout, r_sym.stdout

        r_nf = run_trg(["view", str(noop), "--symbol", "missing"])
        assert r_nf.returncode == 1
        assert "[status: DEFINITELY_NOT_FOUND," in r_nf.stderr, r_nf.stderr
        assert "PARSER_DEGRADED" not in r_nf.stderr, r_nf.stderr

        r_blk_noop = run_trg(["view", f"{noop}:2", "--block"])
        assert r_blk_noop.returncode == 0, r_blk_noop.stderr
        assert "[block: L2-L4]" in r_blk_noop.stdout, r_blk_noop.stdout

        # 2. Interface single-line & multi-line header `--block`, plus multiline `@Anno({...})` header `--block`
        edge = tmp / "Edge.java"
        edge.write_text("""public interface Repo {
    void singleAbs(int x);
    void multiAbs(
        int x,
        int y
    );
}

public class C {
    public void multiAnno(
        @Anno({
            A,
            B
        })
        int x
    ) {
        int body = 1;
    }
}
""")
        r_abs1 = run_trg(["view", f"{edge}:2", "--block"])
        assert r_abs1.returncode == 0, r_abs1.stderr
        assert "[block: L2-L2]" in r_abs1.stdout, r_abs1.stdout
        assert "void singleAbs(int x);" in r_abs1.stdout, r_abs1.stdout

        r_abs2 = run_trg(["view", f"{edge}:3", "--block"])
        assert r_abs2.returncode == 0, r_abs2.stderr
        assert "[block: L3-L6]" in r_abs2.stdout, r_abs2.stdout
        assert "int y" in r_abs2.stdout and ");" in r_abs2.stdout, r_abs2.stdout

        r_anno = run_trg(["view", f"{edge}:10", "--block"])
        assert r_anno.returncode == 0, r_anno.stderr
        assert "[block: L10-L18]" in r_anno.stdout, r_anno.stdout
        assert "int body = 1;" in r_anno.stdout, r_anno.stdout

        # 3. PascalCase call inside multiline parens (`depth_before_paren > 0`) must NOT leak scope/decl
        paren_decl = tmp / "ParenDecl.java"
        paren_decl.write_text("""public class Caller {
    public void run() {
        outer(
            Builder(
                arg
            )
        );
    }
}
""")
        r_pgrp = run_trg(["-n", "--group-by-scope", "arg", str(paren_decl)])
        assert r_pgrp.returncode == 0, r_pgrp.stderr
        assert "Builder()" not in r_pgrp.stdout, r_pgrp.stdout
        assert "public void run()" in r_pgrp.stdout, r_pgrp.stdout

        r_pblk = run_trg(["view", f"{paren_decl}:5", "--block"])
        assert r_pblk.returncode == 0, r_pblk.stderr
        assert "arg" in r_pblk.stdout, r_pblk.stdout

        # 4. First-line parameter brace annotation `@Anno({A, B})` on wrapped/Allman signatures
        kr_wrap = tmp / "KRWrap.java"
        kr_wrap.write_text("""public class KRWrap {
    public int foo(@Anno({A, B}) int x,
                   int y) {
        return x + y;
    }

    public int allman(@Anno({A, B}) int x)
    {
        return x;
    }
}
""")
        r_kr_sym = run_trg(["symbols", str(kr_wrap), "--json"])
        assert r_kr_sym.returncode == 0, r_kr_sym.stderr
        kr_syms = {(s["scope"], s["name"]): s for s in json.loads(r_kr_sym.stdout)}
        assert kr_syms[("KRWrap", "foo")]["range"] == [2, 5], kr_syms[("KRWrap", "foo")]
        assert kr_syms[("KRWrap", "allman")]["range"] == [7, 10], kr_syms[("KRWrap", "allman")]

        r_kr_grp = run_trg(["-F", "-n", "--group-by-scope", "return x + y", str(kr_wrap)])
        assert r_kr_grp.returncode == 0, r_kr_grp.stderr
        assert "public int foo()" in r_kr_grp.stdout, r_kr_grp.stdout

        r_kr_blk = run_trg(["view", f"{kr_wrap}:4", "--block"])
        assert r_kr_blk.returncode == 0, r_kr_blk.stderr
        assert "[block: L2-L5]" in r_kr_blk.stdout, r_kr_blk.stdout


def test_multiline_return_type_compact_ctor_and_utf8_json():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)

        # 1. Multiline return type + method name, 3-line generic + @Override, interface method,
        #    and Java record compact constructors (+ negative cases for multiline fields / static field)
        demo = tmp / "Demo.java"
        demo.write_text("""import java.util.Map;
import java.util.List;

class Demo {
    private static final Map<String, Integer>
            DEFAULT_MAP = Map.of();

    @Override
    private static Map<Integer, Map<String, Integer>>
            loadValues(
                    String name) {
        return Map.of();
    }

    private static <T extends Comparable<T>>
            List<T>
            sortItems(List<T> items) {
        return items;
    }

    record Pair(int id) {
        static final Pair ZERO = new Pair(0);

        public Pair {
            if (id < 0) throw new IllegalArgumentException();
        }
    }

    record Box(int v) {
        Box {
            if (v < 0) v = 0;
        }
    }

    record Empty(int v) {
        public Empty {}
    }

    record AllmanRec(int v) {
        public AllmanRec
        {
            if (v < 0) v = 0;
        }
    }
}

interface AsyncRepo {
    Map<String, List<Integer>>
            fetchIndex(String key);
}
""")
        r_sym = run_trg(["symbols", str(demo), "--json"])
        assert r_sym.returncode == 0, r_sym.stderr
        syms = json.loads(r_sym.stdout)
        by_key = {(s["scope"], s["name"], s["kind"]): s for s in syms}

        # Negative cases: multiline field & static record field must NOT be treated as methods/constructors
        assert ("Demo", "DEFAULT_MAP", "method") not in by_key, by_key
        assert ("Pair", "ZERO", "constructor") not in by_key, by_key

        # Multiline return type + @Override decorator snapping
        lv = by_key[("Demo", "loadValues", "method")]
        assert lv["range"] == [8, 13], lv
        assert "Map<Integer, Map<String, Integer>> loadValues(" in lv["detail"], lv

        # 3-line generic + return type + method name
        si = by_key[("Demo", "sortItems", "method")]
        assert si["range"] == [15, 19], si

        # Record compact constructors (public, package-private, single-line {}, Allman)
        assert by_key[("Pair", "Pair", "constructor")]["range"] == [24, 26], by_key[("Pair", "Pair", "constructor")]
        assert by_key[("Box", "Box", "constructor")]["range"] == [30, 32], by_key[("Box", "Box", "constructor")]
        assert by_key[("Empty", "Empty", "constructor")]["range"] == [36, 36], by_key[("Empty", "Empty", "constructor")]
        assert by_key[("AllmanRec", "AllmanRec", "constructor")]["range"] == [40, 43], by_key[("AllmanRec", "AllmanRec", "constructor")]

        # Interface multiline return-type method terminated by ';'
        fi = by_key[("AsyncRepo", "fetchIndex", "method")]
        assert fi["range"] == [48, 49], fi

        # View by symbol must succeed (no false DEFINITELY_NOT_FOUND)
        r_view_lv = run_trg(["view", str(demo), "--symbol", "loadValues"])
        assert r_view_lv.returncode == 0, r_view_lv.stderr
        assert "[boundary: VERIFIED]" in r_view_lv.stdout, r_view_lv.stdout
        assert "loadValues(" in r_view_lv.stdout, r_view_lv.stdout

        # Disambiguation on record with compact constructor: bare name selects record; Pair::Pair selects ctor
        r_view_pair = run_trg(["view", str(demo), "--symbol", "Pair"])
        assert r_view_pair.returncode == 0, r_view_pair.stderr
        assert "record Pair(int id)" in r_view_pair.stdout, r_view_pair.stdout

        r_view_ctor = run_trg(["view", str(demo), "--symbol", "Pair::Pair"])
        assert r_view_ctor.returncode == 0, r_view_ctor.stderr
        assert "public Pair {" in r_view_ctor.stdout, r_view_ctor.stdout

        # Scope & group-by-scope parity for multiline return-type and compact constructor
        r_scope = run_trg(["-n", "--scope", "-F", "return Map.of();", str(demo)])
        assert r_scope.returncode == 0, r_scope.stderr
        assert "[loadValues 8-13; confirmed]" in r_scope.stdout, r_scope.stdout

        r_grp = run_trg(["-n", "--group-by-scope", "-F", "IllegalArgumentException", str(demo)])
        assert r_grp.returncode == 0, r_grp.stderr
        assert "public Pair()" in r_grp.stdout, r_grp.stdout

        # 2. UTF-8 multibyte detail truncation must produce valid UTF-8 JSON (CLI & MCP)
        utf = tmp / "UtfSample.java"
        utf.write_text('class UtfSample {\n    static String message() { return "x' + ('中文' * 30) + '🚀"; }\n}\n', encoding="utf-8")

        r_utf_raw = subprocess.run([TRG_BIN, "symbols", str(utf), "--json"], capture_output=True)
        assert r_utf_raw.returncode == 0, r_utf_raw.stderr.decode("utf-8", errors="replace")
        utf_stdout = r_utf_raw.stdout.decode("utf-8", errors="strict")
        utf_syms = json.loads(utf_stdout)
        msg_sym = [s for s in utf_syms if s["name"] == "message"][0]
        assert msg_sym["detail"].endswith("..."), msg_sym["detail"]
        assert len(msg_sym["detail"].encode("utf-8")) <= 100, len(msg_sym["detail"].encode("utf-8"))

        # MCP trg_symbols + trg_view parity on UTF-8 and multiline return type
        proc, call = mcp_session()
        try:
            r_mcp_utf = call("tools/call", {"name": "trg_symbols", "arguments": {"path": str(utf), "format": "json"}}, 2)
            mcp_utf = r_mcp_utf["result"]["structuredContent"]
            assert len(mcp_utf["symbols"]) == 2, mcp_utf

            r_mcp_lv = call("tools/call", {"name": "trg_view", "arguments": {"path": str(demo), "symbol": "loadValues", "format": "json"}}, 3)
            mcp_lv = r_mcp_lv["result"]["structuredContent"]
            assert mcp_lv["selection_status"] == "found", mcp_lv
            assert mcp_lv["symbol"]["range_reliability"] == "observed_close", mcp_lv
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)


def test_inline_declarations_and_contextual_keywords():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)

        # 1. Remaining.java patterns + multi-line wrapped inline interface + inline class with fields + yield statement
        rem = tmp / "Remaining.java"
        rem.write_text("""class Remaining {
    interface Gate { boolean check(int id); }
    @FunctionalInterface interface Window { String reason(int code); }
    int first(){return 1;} int second(){return 2;} int third(){return 3;}
    static class Item { Item(int id) {} }
    private static final class Outcome { final long when; final String key; Outcome(long when, String key) { this.when = when; this.key = key; } }
    public boolean permits(int id) {
        int val = switch (id) { default -> { yield 1; } };
        return val > 0;
    }
    public String yield(int n) {
        return String.valueOf(n);
    }
    interface ManagedRows { String move(String base, String dest,
        String extra); }
    public boolean allows(int id) {
        return id > 0;
    }
}
""")
        r_sym = run_trg(["symbols", str(rem), "--json"])
        assert r_sym.returncode == 0, r_sym.stderr
        syms = json.loads(r_sym.stdout)
        by_key = {(s["scope"], s["name"], s["kind"]): s for s in syms}

        # Inline interfaces + their methods
        assert by_key[("Remaining", "Gate", "interface")]["range"] == [2, 2], by_key
        assert by_key[("Gate", "check", "method")]["range"] == [2, 2], by_key
        assert by_key[("Remaining", "Window", "interface")]["range"] == [3, 3], by_key
        assert by_key[("Window", "reason", "method")]["range"] == [3, 3], by_key

        # Same-line sibling methods
        assert by_key[("Remaining", "first", "method")]["range"] == [4, 4], by_key
        assert by_key[("Remaining", "second", "method")]["range"] == [4, 4], by_key
        assert by_key[("Remaining", "third", "method")]["range"] == [4, 4], by_key

        # Inline class + constructor (even after inline fields)
        assert by_key[("Remaining", "Item", "class")]["range"] == [5, 5], by_key
        assert by_key[("Item", "Item", "constructor")]["range"] == [5, 5], by_key
        assert by_key[("Remaining", "Outcome", "class")]["range"] == [6, 6], by_key
        assert by_key[("Outcome", "Outcome", "constructor")]["range"] == [6, 6], by_key

        # Contextual keyword method names (permits, yield) without leaking yield statements
        assert by_key[("Remaining", "permits", "method")]["range"] == [7, 10], by_key
        assert by_key[("Remaining", "yield", "method")]["range"] == [11, 13], by_key

        # Multi-line wrapped inline interface method closed cleanly with ';' before '}'
        assert by_key[("Remaining", "ManagedRows", "interface")]["range"] == [14, 15], by_key
        assert by_key[("ManagedRows", "move", "method")]["range"] == [14, 15], by_key
        assert by_key[("Remaining", "allows", "method")]["range"] == [16, 18], by_key

        # Ensure view --symbol permits works cleanly (NO false DEFINITELY_NOT_FOUND)
        r_view_p = run_trg(["view", str(rem), "--symbol", "permits"])
        assert r_view_p.returncode == 0, r_view_p.stderr
        assert "[boundary: VERIFIED]" in r_view_p.stdout, r_view_p.stdout
        assert "public boolean permits(int id)" in r_view_p.stdout, r_view_p.stdout

        # Ensure view --symbol Gate::check works
        r_view_gc = run_trg(["view", str(rem), "--symbol", "Gate::check"])
        assert r_view_gc.returncode == 0, r_view_gc.stderr
        assert "[boundary: VERIFIED]" in r_view_gc.stdout, r_view_gc.stdout

        # Ensure MCP trg_symbols reports verified parser_integrity & observed_close
        proc, call = mcp_session()
        try:
            r_mcp = call("tools/call", {"name": "trg_symbols", "arguments": {"path": str(rem), "format": "json"}}, 2)
            sc = r_mcp["result"]["structuredContent"]
            assert sc["parser_integrity"] == "verified", sc
            mv = [s for s in sc["symbols"] if s["name"] == "move"][0]
            assert mv["range"] == [14, 15], mv
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)


def test_anonymous_and_local_exclusion_contract():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)

        # All forms of anonymous inner classes + method-local class + Guard multiline calls
        anon = tmp / "AnonymousCases.java"
        anon.write_text("""class AnonymousCases {
    Runnable a = new Runnable() {
        @Override
        public void run() {}
    };
    void use(Runnable r) {}
    static class Box {
        Box(Runnable r) {}
        void insideBox() {}
    }
    Runnable demo(boolean flag) {
        Runnable b = new Runnable() {
            @Override
            public void run() {
                String tag = "in-local-var-anon";
            }
        };
        use(new Runnable() {
            @Override
            public void run() {
                String tag = "in-arg-anon";
            }
        });
        new Box((Runnable) new Runnable() {
            @Override
            public void run() {}
        });
        Runnable c = new Runnable() {
            @Override public void run() {}
        };
        Runnable d = flag ? new Runnable() {
            public void run() {}
        } : b;
        class LocalHelper {
            void helper() {
                String tag = "in-local-class";
            }
        }
        return new Runnable() {
            public void run() {
                Runnable nested = new Runnable() {
                    public void run() {}
                };
                nested.run();
            }
        };
    }
}
""")
        r_sym = run_trg(["symbols", str(anon), "--json"])
        assert r_sym.returncode == 0, r_sym.stderr
        syms = json.loads(r_sym.stdout)
        names = [s["name"] for s in syms]
        assert "run" not in names, syms
        assert "LocalHelper" not in names, syms
        assert "helper" not in names, syms
        expected = {
            ("", "AnonymousCases", "class"),
            ("AnonymousCases", "use", "method"),
            ("AnonymousCases", "Box", "class"),
            ("Box", "Box", "constructor"),
            ("Box", "insideBox", "method"),
            ("AnonymousCases", "demo", "method"),
        }
        actual = {(s["scope"], s["name"], s["kind"]) for s in syms}
        assert actual == expected, f"Expected {expected}, got {actual}"

        # MCP trg_symbols verified integrity
        proc, call = mcp_session()
        try:
            r_mcp = call("tools/call", {"name": "trg_symbols", "arguments": {"path": str(anon), "format": "json"}}, 2)
            sc = r_mcp["result"]["structuredContent"]
            assert sc["parser_integrity"] == "verified", sc
            assert len(sc["symbols"]) == len(expected), sc["symbols"]
        finally:
            proc.stdin.close()
            proc.wait(timeout=5)

        # --scope and --group-by-scope attribute lines inside anonymous callbacks & local classes to demo()
        r_scope = run_trg(["-n", "--scope", "-F", "in-arg-anon", str(anon)])
        assert r_scope.returncode == 0, r_scope.stderr
        assert "[demo " in r_scope.stdout, r_scope.stdout

        r_grp = run_trg(["-n", "--group-by-scope", "-F", "in-arg-anon", str(anon)])
        assert r_grp.returncode == 0, r_grp.stderr
        assert "Runnable demo()" in r_grp.stdout, r_grp.stdout
        assert "void run()" not in r_grp.stdout, r_grp.stdout

        r_grp_loc = run_trg(["-n", "--group-by-scope", "-F", "in-local-class", str(anon)])
        assert r_grp_loc.returncode == 0, r_grp_loc.stderr
        assert "Runnable demo()" in r_grp_loc.stdout, r_grp_loc.stdout
        assert "LocalHelper" not in r_grp_loc.stdout, r_grp_loc.stdout

        # --block hydration on a line inside an anonymous callback still works
        r_blk = run_trg(["view", f"{anon}:21", "--block"])
        assert r_blk.returncode == 0, r_blk.stderr
        assert "in-arg-anon" in r_blk.stdout, r_blk.stdout

        # Guard.java multiline call must still never leak Builder()
        guard = tmp / "Guard.java"
        guard.write_text("""class Guard {
    static int wrap(int x) { return x; }
    static int Builder(int x) { return x; }
    int call(int arg) {
        return wrap(
            Builder(
                arg
            )
        );
    }
}
""")
        r_g = run_trg(["symbols", str(guard), "--json"])
        assert r_g.returncode == 0, r_g.stderr
        gsyms = {(s["scope"], s["name"], s["kind"]) for s in json.loads(r_g.stdout)}
        assert gsyms == {
            ("", "Guard", "class"),
            ("Guard", "wrap", "method"),
            ("Guard", "Builder", "method"),
            ("Guard", "call", "method"),
        }, gsyms


def test_java_annotation_start_snapping_boundaries():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = pathlib.Path(tmpdir)
        cases = tmp / "AnnotationCases.java"
        cases.write_text("""@interface Reply {}
@interface Handles { Class<?>[] value(); }

class AnnotationCases {
    @Override
    /** example */
    public String toString() { return "ok"; }

    @SuppressWarnings("unused")
    /**
     * nested class docs
     */
    static class Nested {}

    @Deprecated

    void blankGap() {}

    @Handles({IllegalArgumentException.class,
              IllegalStateException.class}) @Reply
    void firstHandler() {}

    @Handles({
        NullPointerException.class
    }) @Reply
    void secondHandler() {}
}
""")

        r_sym = run_trg(["symbols", str(cases), "--json"])
        assert r_sym.returncode == 0, r_sym.stderr
        syms = {s["name"]: s for s in json.loads(r_sym.stdout)}
        expected_cases = {
            "AnnotationCases": (4, [4, 27]),
            "toString": (7, [5, 7]),
            "Nested": (13, [9, 13]),
            "blankGap": (17, [15, 17]),
            "firstHandler": (21, [19, 21]),
            "secondHandler": (26, [23, 26]),
        }
        for name, (exp_line, exp_range) in expected_cases.items():
            assert name in syms, f"missing {name}: {syms.keys()}"
            assert syms[name]["line"] == exp_line, (name, syms[name])
            assert syms[name]["range"] == exp_range, (name, syms[name])

        # Verify view --symbol, view --block, --scope, and --block search agree
        for name, (exp_line, exp_range) in expected_cases.items():
            if name == "AnnotationCases":
                continue
            range_tag = f"L{exp_range[0]}-L{exp_range[1]}"
            r_vs = run_trg(["view", str(cases), "--symbol", name])
            assert r_vs.returncode == 0, (name, r_vs.stderr)
            assert f"lines: {range_tag}]" in r_vs.stdout, (name, r_vs.stdout)

            r_vb = run_trg(["view", f"{cases}:{exp_line}", "--block"])
            assert r_vb.returncode == 0, (name, r_vb.stderr)
            assert f"[block: {range_tag}]" in r_vb.stdout, (name, r_vb.stdout)

            r_sc = run_trg(["-n", "--scope", "-F", f"{name}", str(cases)])
            assert r_sc.returncode == 0, (name, r_sc.stderr)
            assert f"[{name} {exp_range[0]}-{exp_range[1]}; confirmed]" in r_sc.stdout, (name, r_sc.stdout)

            r_sb = run_trg(["--block", "-F", f"{name}", str(cases), "--json"])
            assert r_sb.returncode == 0, (name, r_sb.stderr)
            sb_lines = [json.loads(ln) for ln in r_sb.stdout.splitlines() if ln.strip()]
            matches = [
                obj["data"]
                for obj in sb_lines
                if obj.get("type") == "match" and obj["data"]["line_number"] == exp_line
            ]
            assert matches and matches[0]["block_range"] == exp_range, (name, matches)

        # Controls.java negative & precision checks
        controls = tmp / "Controls.java"
        controls.write_text("""class Controls {
    @Deprecated
    void adjacent() {}

    @SuppressWarnings({
        "unchecked"
    })
    void multiline() {}

    @Deprecated int previousField;
    /** unrelated */
    void afterField() {}

    @Deprecated void previousMethod() {}

    void afterMethod() {}

    /** comment only @Deprecated */
    void commentOnly() {}

    @interface LocalAnnotation {}
    void afterType() {}

    /** docs before the actual annotation */
    @Deprecated
    void docsBefore() {}

    @SuppressWarnings("unused")
    void simpleArgs() {}
}
""")
        r_ctrl = run_trg(["symbols", str(controls), "--json"])
        assert r_ctrl.returncode == 0, r_ctrl.stderr
        csyms = {s["name"]: s for s in json.loads(r_ctrl.stdout)}
        expected_controls = {
            "Controls": (1, [1, 30]),
            "adjacent": (3, [2, 3]),
            "multiline": (8, [5, 8]),
            "afterField": (12, [12, 12]),
            "previousMethod": (14, [14, 14]),
            "afterMethod": (16, [16, 16]),
            "commentOnly": (19, [19, 19]),
            "LocalAnnotation": (21, [21, 21]),
            "afterType": (22, [22, 22]),
            "docsBefore": (26, [25, 26]),
            "simpleArgs": (29, [28, 29]),
        }
        for name, (exp_line, exp_range) in expected_controls.items():
            assert name in csyms, f"missing control {name}: {csyms.keys()}"
            assert csyms[name]["line"] == exp_line, (name, csyms[name])
            assert csyms[name]["range"] == exp_range, (name, csyms[name])

        # Also check view --symbol, view --block, --scope, and --block search on controls
        for name in ("adjacent", "multiline", "afterField", "afterMethod", "commentOnly", "afterType", "docsBefore", "simpleArgs"):
            exp_line, exp_range = expected_controls[name]
            range_tag = f"L{exp_range[0]}-L{exp_range[1]}"
            r_vs = run_trg(["view", str(controls), "--symbol", name])
            assert r_vs.returncode == 0, (name, r_vs.stderr)
            assert f"lines: {range_tag}]" in r_vs.stdout, (name, r_vs.stdout)

            r_vb = run_trg(["view", f"{controls}:{exp_line}", "--block"])
            assert r_vb.returncode == 0, (name, r_vb.stderr)
            assert f"[block: {range_tag}]" in r_vb.stdout, (name, r_vb.stdout)

            r_sc = run_trg(["-n", "--scope", "-F", f"{name}(", str(controls)])
            assert r_sc.returncode == 0, (name, r_sc.stderr)
            assert f"[{name} {exp_range[0]}-{exp_range[1]}; confirmed]" in r_sc.stdout, (name, r_sc.stdout)

            r_sb = run_trg(["--block", "-F", f"{name}(", str(controls), "--json"])
            assert r_sb.returncode == 0, (name, r_sb.stderr)
            sb_lines = [json.loads(ln) for ln in r_sb.stdout.splitlines() if ln.strip()]
            matches = [
                obj["data"]
                for obj in sb_lines
                if obj.get("type") == "match" and obj["data"]["line_number"] == exp_line
            ]
            assert matches and matches[0]["block_range"] == exp_range, (name, matches)


def main():
    print(f"Running First-Class Java Support qualification suite using: {TRG_BIN}")
    test_file_type_registration_and_filter()
    print("  [PASS] test_file_type_registration_and_filter")
    test_java_types_methods_annotations_and_multiline_signatures()
    print("  [PASS] test_java_types_methods_annotations_and_multiline_signatures")
    test_enum_constants_and_false_positive_defenses()
    print("  [PASS] test_enum_constants_and_false_positive_defenses")
    test_disambiguation_and_allman_class()
    print("  [PASS] test_disambiguation_and_allman_class")
    test_block_fold_focus_def_first_and_code_only()
    print("  [PASS] test_block_fold_focus_def_first_and_code_only")
    test_multiline_empty_braces_and_header_block_view()
    print("  [PASS] test_multiline_empty_braces_and_header_block_view")
    test_multiline_return_type_compact_ctor_and_utf8_json()
    print("  [PASS] test_multiline_return_type_compact_ctor_and_utf8_json")
    test_inline_declarations_and_contextual_keywords()
    print("  [PASS] test_inline_declarations_and_contextual_keywords")
    test_anonymous_and_local_exclusion_contract()
    print("  [PASS] test_anonymous_and_local_exclusion_contract")
    test_java_annotation_start_snapping_boundaries()
    print("  [PASS] test_java_annotation_start_snapping_boundaries")
    print("ALL test_java_symbols.py tests PASSED successfully!")


if __name__ == "__main__":
    main()
