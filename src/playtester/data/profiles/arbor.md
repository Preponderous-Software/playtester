**This session drives the real Windows desktop.** The Arbor client
(Minecraft 26.3 with the Arbor agent) runs on the Windows machine that hosts
WSL; your keys and clicks are real input and `pt` brings the game to the
front before each command. Only one session can run at a time. Never press
Alt+Tab, the Windows key or Alt+F4, and never click outside the game.

**Starting.** pt cannot start Minecraft (the Minecraft Launcher needs a
Microsoft login), so the profile only attaches. The owner starts the client
(the Arbor desktop app, then Play) and joins the Arbor server; then
`pt start --profile arbor --attach --game-dir <server folder>`, where the
server folder is the Arbor server's folder as WSL sees it (for example
`~/arbor-server`). `pt stop` leaves the game running.

**Coordinates are screenshot pixels.** `pt shot` saves 1280x720 images;
give `pt click X Y` the position you see in the screenshot and `pt` scales
it.

**Focus and the pause menu.** When Minecraft loses focus it may open the
pause menu ("Game Menu": Back to Game, Mods, Options, Disconnect). Take a
screenshot first; if the menu is up, click "Back to Game" (or press
`Escape` once). Pressing `Escape` in the world opens that menu.

**Chat and commands.** `t` opens chat (`/` opens it with a slash already
typed). Then `pt type "/balance"` and `pt key Return`. Replies appear as
plain white lines above the chat box, bottom left, and fade after about ten
seconds: screenshot within a second or two. Press `t` again to see recent
lines. `Escape` closes chat without sending. Mod replies are also in the
server's log (`pt events` shows errors from it as `log_error`).

**Moving.** `w a s d` move, `space` jumps, `Shift_L` sneaks; the mouse
turns the view: `pt look DX DY` (+ right / + down), not `pt move`. Holds:
`pt hold w 2`. `e` opens the inventory, `Escape` closes it.

**Arbor's screens.** In the pause menu, "Mods" lists the client's mods
and what the server reports ("On this server"); a red "!" marks a mod that
did not load.

**Mods on the server.** Ask `/help` for the commands the server has. Mods
ported from Dans Plugins include medieval-economy (`/balance`,
`/deposit [amount]`, `/withdraw <amount>`, `/econ`), mailboxes (`/mail` with
send, list, read and delete: messages to other players, online or offline)
and kdr (`/kdr`, `/kdrtop [count]`; `/kdrboard` needs operator level 2). New players start with 0 coins.

**The probe.** There is none yet: judge by screenshots and the server's
log. `pt events` lists `log_error` events from the server's log.
