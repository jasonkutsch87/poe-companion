"""Path of Building's calculator in a process of its own: python pob_host.py <PoB folder> [lua library]

One JSON job per line on stdin, one JSON answer per line on stdout. Uses the lua51.dll that comes with PoB, so there is no extra
program to install. No network. What the Lua side may do is limited in pob_host.lua.
"""
import ctypes, json, os, sys, threading

C = ctypes
HERE = os.path.dirname(os.path.abspath(__file__))


def run(folder, lib):
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")   # answers only; anything the libraries print goes nowhere
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)

    def reply(d):
        out.write((d if isinstance(d, str) else json.dumps(d)).replace("\n", " ") + "\n")
        out.flush()
    try:
        with open(os.path.join(HERE, "pob_host.lua"), "rb") as fh:
            code = fh.read()
        os.chdir(folder)          # relative paths from here on: Lua can't open folders with non-English letters by name
        if sys.platform == "win32":
            os.add_dll_directory(folder)
            lib = lib or os.path.join(folder, "lua51.dll")
        L = C.CDLL(lib, mode=C.RTLD_GLOBAL)   # PoB's lua-utf8 module looks for it
    except OSError as ex:
        return reply({"error": f"Couldn't load Path of Building's Lua: {ex}"})
    P, S = C.c_void_p, C.c_size_t
    for name, res, args in (("luaL_newstate", P, []), ("luaL_openlibs", None, [P]), ("luaL_loadbuffer", C.c_int, [P, C.c_char_p, S, C.c_char_p]),
                            ("lua_pcall", C.c_int, [P, C.c_int, C.c_int, C.c_int]), ("lua_tolstring", P, [P, C.c_int, C.POINTER(S)]),
                            ("lua_pushlstring", None, [P, C.c_char_p, S]), 
                            ("lua_getfield", None, [P, C.c_int, C.c_char_p]), ("lua_settop", None, [P, C.c_int])):
        f = getattr(L, name)
        f.restype, f.argtypes = res, args
    GLOBALS = -10002
    st = L.luaL_newstate()
    L.luaL_openlibs(st)

    def text(i):
        n = S()
        p = L.lua_tolstring(st, i, C.byref(n))
        return C.string_at(p, n.value) if p else b""

    def call(nargs, nres):
        if L.lua_pcall(st, nargs, nres, 0):
            msg = text(-1).decode("utf-8", "replace")
            L.lua_settop(st, 0)
            raise RuntimeError(msg)
    # the installed layout (lua\ next to the program) and the repository's (runtime\lua next to src\)
    paths = b"package.path='./?.lua;./lua/?.lua;./lua/?/init.lua;../runtime/lua/?.lua;../runtime/lua/?/init.lua' "
    cpath = os.environ.get("POB_CPATH", "./?.dll").encode()
    code = paths + b"package.cpath='" + cpath + b"' " + code
    try:
        if L.luaL_loadbuffer(st, code, len(code), b"=pob_host"):
            raise RuntimeError(text(-1).decode("utf-8", "replace"))
        call(0, 0)
    except Exception as ex:
        return reply({"error": str(ex)})
    reply({"ready": True})
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        try:
            L.lua_getfield(st, GLOBALS, b"host_handle")
            line = line.strip()
            L.lua_pushlstring(st, line, len(line))
            call(1, 1)
            ans = text(-1).decode("utf-8", "replace")
            L.lua_settop(st, 0)
            reply(ans)
        except Exception as ex:
            reply({"error": str(ex)})


if __name__ == "__main__":
    threading.stack_size(64 * 1024 * 1024)   # PoB recurses deeply
    t = threading.Thread(target=run, args=(os.path.abspath(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else None))
    t.start()
    t.join()
