-- Runs Path of Building's calculator without its window, with the PoB folder as the current folder. Used by the website (site/engine/build_data.py).
-- Works with an installed PoB (Windows) and with our own download of the same files. PoB: MIT licence, (c) David Gowor and contributors.
-- The PoB folder is only read: writing, deleting, starting programs and PoB's own settings file (it holds the GGG login) are blocked.
local missing = {}
local real_open, real_loadstring = io.open, loadstring

local function blocked(name)
  name = name:lower():gsub("\\", "/")
  return name:match("settings%.xml$") or name:match("first%.run$")
end
io.open = function(name, mode)
  mode = mode or "r"
  if mode:find("[wa+]") or blocked(name) then return nil, name .. ": No such file or directory", 2 end
  local f, err = real_open(name, mode)
  if not f then
    local jewel = name:match("TimelessJewelData[/\\](%w+)%.zip$")
    if jewel then missing[jewel] = true end
  end
  return f, err
end
io.popen, os.execute, os.remove, os.rename, os.exit, io.read = nil, nil, function() end, function() end, function() end, function() end
print = function() end

local function strip(path)   -- some files start with a "#@" line
  local fh, err = real_open(path, "rb")
  if not fh then return nil, err end
  local s = fh:read("*a")
  fh:close()
  return real_loadstring((s:gsub("^\239\187\191", ""):gsub("^#[^\n]*\n", "\n")), "@" .. path)
end
loadfile = strip
dofile = function(path) return assert(strip(path))() end
local real_require = require
require = function(name)
  if name == "lcurl.safe" or name == "socket" or name == "lzip" then return nil end   -- no network
  return real_require(name)
end

-- ---- what PoB's window program normally provides
__callbackTable__ = {}
function SetCallback(name, f) __callbackTable__[name] = f end
function GetCallback(name) return __callbackTable__[name] end
function SetMainObject(o) __mainObject__ = o end
function runCallback(name, ...)
  if __callbackTable__[name] then return __callbackTable__[name](...) end
  if __mainObject__ and __mainObject__[name] then return __mainObject__[name](__mainObject__, ...) end
end
local image = {}
image.__index = image
function image:Load() self.valid = true end
function image:Unload() self.valid = false end
function image:IsValid() return self.valid end
function image:IsLoading() return false end
function image:SetLoadingPriority() end
function image:ImageSize() return 1, 1 end
function image:LoadArtRectangle() end
function image:LoadArtArcBand() end
function NewImageHandle() return setmetatable({}, image) end
function GetScreenSize() return 1920, 1080 end
function GetVirtualScreenSize() return 1920, 1080 end
function GetScreenScale() return 1 end
function GetDPIScaleOverridePercent() return 1 end
function DrawStringWidth() return 1 end
function DrawStringCursorIndex() return 0 end
function StripEscapes(t) return (t:gsub("%^%d", ""):gsub("%^x%x%x%x%x%x%x", "")) end
function GetAsyncCount() return 0 end
function GetCloudProvider() return nil, nil, nil end
function GetCursorPos() return 0, 0 end
function Deflate() return "" end
-- timeless jewel tables are zlib data; PoB brings zlib1.dll
local ffi = require("ffi")
ffi.cdef [[ int uncompress(char *dest, unsigned long *destLen, const char *source, unsigned long sourceLen); ]]
local zlib
function Inflate(d)
  zlib = zlib or ffi.load(ffi.os == "Windows" and "./zlib1.dll" or "libz.so.1")
  local size = math.max(16e6, #d * 4)
  while size <= 6e8 do
    local buf, n = ffi.new("char[?]", size), ffi.new("unsigned long[1]", size)
    local r = zlib.uncompress(buf, n, d, #d)
    if r == 0 then return ffi.string(buf, n[0]) end
    if r ~= -5 then return nil end   -- -5 = the buffer was too small
    size = size * 2
  end
end
function GetTime() return 0 end
function GetScriptPath() return "." end
function GetRuntimePath() return "." end
function GetUserPath() return "./no-user-folder" end
function GetWorkDir() return "." end
for _, n in ipairs { "NewArtHandle", "SetClearColor", "SetDrawLayer", "GetDrawLayer", "SetViewport", "SetBlendMode", "SetDrawColor", "GetDrawColor",
  "SetDPIScaleOverridePercent", "DrawImage", "DrawImageQuad", "DrawString", "RenderInit", "NewFileSearch", "SetWindowTitle", "SetCursorPos", "ShowCursor",
  "IsKeyDown", "Copy", "Paste", "MakeDir", "RemoveDir", "SetWorkDir", "LaunchSubScript", "AbortSubScript", "IsSubScriptRunning", "ConPrintf", "ConPrintTable",
  "ConExecute", "ConClear", "SpawnProcess", "OpenURL", "SetProfiling", "TakeScreenshot", "Restart", "Exit", "SetForeground" } do
  _G[n] = _G[n] or function() end
end
function PCall(f, ...)
  local r = { pcall(f, ...) }
  if r[1] then return nil, unpack(r, 2) end
  return r[2]
end
local function module(name) return assert(strip(name:match("%.lua$") and name or name .. ".lua")) end
function LoadModule(name, ...) return module(name)(...) end
function PLoadModule(name, ...) return PCall(module(name), ...) end

-- ---- start PoB
arg = {}
dofile("Launch.lua")
__mainObject__.CheckForUpdate = function() end
runCallback("OnInit")
runCallback("OnFrame")
if __mainObject__.promptMsg then error("Path of Building did not start: " .. StripEscapes(tostring(__mainObject__.promptMsg)), 0) end
local main = __mainObject__.main
local json = require("dkjson")

local function open_build(xml)
  __mainObject__.promptMsg = nil
  main:SetMode("BUILD", false, "", xml)
  runCallback("OnFrame")
  if __mainObject__.promptMsg then error(StripEscapes(tostring(__mainObject__.promptMsg)), 0) end
  return main.modes["BUILD"]
end
local function recalc(b)
  b.buildFlag = true
  runCallback("OnFrame")
  if __mainObject__.promptMsg then error(StripEscapes(tostring(__mainObject__.promptMsg)), 0) end
end

local ops = {}
-- The same build with freshly calculated stats, as PoB would save it.
function ops.recalc(job)
  local b = open_build(job.xml)
  recalc(b)
  return { xml = assert(b:SaveDB("build"), "could not save the build") }
end

function host_handle(text)
  local job = json.decode(text)
  missing = {}
  local ok, r = pcall(function() return assert(ops[job.op], "unknown job")(job) end)
  if not ok then r = { error = tostring(r) } end
  r.missing = {}
  for j in pairs(missing) do if real_open("Data/TimelessJewelData/" .. j .. ".zip.part0", "rb") == nil then r.missing[#r.missing + 1] = j end end
  r.version = __mainObject__.versionNumber
  return json.encode(r)
end
