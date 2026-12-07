-- adapters/bizhawk/bridge.lua
-- Pause-and-step N64 bridge for BizHawk (compatible with Option 1 FFmpeg MP4 recording).

local function get_script_dir()
    local src = debug.getinfo(1, "S").source
    if src:sub(1, 1) == "@" then
        src = src:sub(2)
    end
    return (src:match("^(.*)[/\\]") or "."):gsub("\\", "/")
end

local IPC_DIR = get_script_dir() .. "/ipc"
local CMD_FILE = IPC_DIR .. "/cmd.txt"
local RESP_TMP = IPC_DIR .. "/resp.tmp"
local RESP_FILE = IPC_DIR .. "/resp.txt"
local FINAL_PNG = IPC_DIR .. "/final.png"

local function clear_analog()
    -- BizHawk's joypad.setanalog creates sticky autoholds; empty string clears them.
    joypad.setanalog({ ["X Axis"] = "", ["Y Axis"] = "" }, 1)
end

local function write_response(lines)
    local f, err = io.open(RESP_TMP, "w")
    if not f then
        console.log("[bridge.lua] ERROR writing resp.tmp: " .. tostring(err))
        return
    end
    f:write(table.concat(lines, "\n") .. "\n")
    f:close()
    os.remove(RESP_FILE)
    os.rename(RESP_TMP, RESP_FILE)
end

local function parse_command_file(text)
    local cmd = { id = "0", op = "PING", samples = 4, path = "", segments = {} }
    for line in text:gmatch("[^\r\n]+") do
        local key, rest = line:match("^(%S+)%s*(.*)$")
        if key == "ID" then
            cmd.id = rest
        elseif key == "OP" then
            cmd.op = rest
        elseif key == "SAMPLES" then
            cmd.samples = tonumber(rest) or 4
        elseif key == "PATH" then
            cmd.path = rest
        elseif key == "SEG" then
            local frames, sx, sy, btn_csv = rest:match("^(%d+)%s+(-?%d+)%s+(-?%d+)%s*(.*)$")
            if frames then
                local btns = {}
                if btn_csv and btn_csv ~= "" and btn_csv ~= "NONE" then
                    for b in btn_csv:gmatch("[^,]+") do
                        local trimmed = b:match("^%s*(.-)%s*$")
                        if trimmed ~= "" then
                            btns[trimmed] = true
                        end
                    end
                end
                table.insert(cmd.segments, {
                    frames = tonumber(frames),
                    x = tonumber(sx),
                    y = tonumber(sy),
                    buttons = btns,
                })
            end
        end
    end
    return cmd
end

local function compute_sample_schedule(total_frames, num_samples)
    local schedule = {}
    if total_frames <= 0 or num_samples <= 0 then
        return schedule, 0
    end
    local count = math.min(num_samples, total_frames)
    for i = 1, count do
        local target = math.max(1, math.floor((total_frames * i) / count + 0.5))
        if target > total_frames then
            target = total_frames
        end
        schedule[target] = i
    end
    return schedule, count
end

local function execute_step(cmd)
    local start_frame = emu.framecount()
    local total_frames = 0
    for _, seg in ipairs(cmd.segments) do
        total_frames = total_frames + seg.frames
    end

    if total_frames == 0 then
        client.pause()
        client.screenshot(FINAL_PNG)
        write_response({
            "ID " .. cmd.id,
            "STATUS OK",
            "START_FRAME " .. tostring(start_frame),
            "END_FRAME " .. tostring(start_frame),
            "SAMPLES 0",
        })
        return
    end

    local schedule, sample_count = compute_sample_schedule(total_frames, cmd.samples)
    local elapsed = 0

    client.unpause()
    for _, seg in ipairs(cmd.segments) do
        local use_analog = (seg.x ~= 0 or seg.y ~= 0)
        for _ = 1, seg.frames do
            if next(seg.buttons) ~= nil then
                joypad.set(seg.buttons, 1)
            end
            if use_analog then
                joypad.setanalog({ ["X Axis"] = seg.x, ["Y Axis"] = seg.y }, 1)
            else
                clear_analog()
            end
            emu.frameadvance()
            elapsed = elapsed + 1

            local slot = schedule[elapsed]
            if slot then
                client.screenshot(IPC_DIR .. "/sample_" .. tostring(slot) .. ".png")
            end
        end
    end

    clear_analog()
    client.pause()
    client.screenshot(FINAL_PNG)
    local end_frame = emu.framecount()

    write_response({
        "ID " .. cmd.id,
        "STATUS OK",
        "START_FRAME " .. tostring(start_frame),
        "END_FRAME " .. tostring(end_frame),
        "SAMPLES " .. tostring(sample_count),
    })
end

local function handle_command(cmd)
    if cmd.op == "PING" then
        local fc = emu.framecount()
        write_response({
            "ID " .. cmd.id,
            "STATUS OK",
            "START_FRAME " .. tostring(fc),
            "END_FRAME " .. tostring(fc),
            "SAMPLES 0",
        })
    elseif cmd.op == "CAPTURE" then
        client.pause()
        client.screenshot(FINAL_PNG)
        local fc = emu.framecount()
        write_response({
            "ID " .. cmd.id,
            "STATUS OK",
            "START_FRAME " .. tostring(fc),
            "END_FRAME " .. tostring(fc),
            "SAMPLES 0",
        })
    elseif cmd.op == "STEP" then
        execute_step(cmd)
    elseif cmd.op == "SAVE" and cmd.path ~= "" then
        savestate.save(cmd.path)
        local fc = emu.framecount()
        write_response({
            "ID " .. cmd.id,
            "STATUS OK",
            "START_FRAME " .. tostring(fc),
            "END_FRAME " .. tostring(fc),
            "SAMPLES 0",
        })
    elseif cmd.op == "LOAD" and cmd.path ~= "" then
        savestate.load(cmd.path)
        client.pause()
        client.screenshot(FINAL_PNG)
        local fc = emu.framecount()
        write_response({
            "ID " .. cmd.id,
            "STATUS OK",
            "START_FRAME " .. tostring(fc),
            "END_FRAME " .. tostring(fc),
            "SAMPLES 0",
        })
    else
        write_response({
            "ID " .. cmd.id,
            "STATUS ERROR unknown op " .. tostring(cmd.op),
        })
    end
end

console.log("[bridge.lua] Ready. IPC dir: " .. IPC_DIR)
console.log("[bridge.lua] Emulator paused; waiting for harness/step_n64.py commands...")
clear_analog()
client.pause()

while true do
    local f = io.open(CMD_FILE, "r")
    if f then
        local content = f:read("*a")
        f:close()
        os.remove(CMD_FILE)

        local cmd = parse_command_file(content or "")
        local ok, err = pcall(handle_command, cmd)
        if not ok then
            clear_analog()
            client.pause()
            console.log("[bridge.lua] ERROR: " .. tostring(err))
            write_response({
                "ID " .. cmd.id,
                "STATUS ERROR " .. tostring(err):gsub("[\r\n]+", " "),
            })
        end
    end

    -- Yield keeps BizHawk responsive and pauses AVI/MP4 output while Claude thinks.
    emu.yield()
end