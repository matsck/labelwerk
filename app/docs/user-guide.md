# Stickerbox — user guide

Stickerbox prints labels on the label printer from any phone or computer on
the home network. Open it in a browser:

- **http://labels.local** — Windows, Mac, iPhone, most Linux
- **http://&lt;server IP&gt;** — always works; use it on Android if `.local` doesn't open

On a phone, **Add to home screen** gives you an app icon.

> Something not working? See [When something goes wrong](#when-something-goes-wrong).

## The top bar

| You see | It means |
|---|---|
| 🟢 **… · 40 × 30 mm loaded** | The printer is on and ready; the size is read from the roll. |
| 🟠 **Printer off or out of range — jobs wait** | The printer is off, asleep or too far away. Print anyway: jobs wait and print once it's on. |
| 🟠 **Out of labels / Lid open / Labels jammed — jobs wait** | Fix it and waiting jobs continue. |
| 🔴 **Printer server not reachable** | The printer service isn't running — see the technical reference. |

The **size box** chooses the label size you design for; "· loaded" marks the
roll in the printer. Tap the status pill for printer details. With several
printers there's also a **printer box**: see [Several printers](#several-printers).

## Printing PDFs (batch print)

1. Open **Batch print** and drop one or more PDFs (or images) on the box, or tap it to choose them. Every PDF page becomes one label. **Add more files** adds further files at any time.
2. Set **copies per page** with − / +. `0` skips a page. **All pages: 0 1 2** sets every page of every file.
3. With several files, **↑ / ↓** change the order and **Remove** drops a file.
4. Press **Print N**. Everything — all files, all pages, all copies — comes out as one continuous strip, in the order shown.

Limits: 25 MB per file, the first 100 pages of a PDF (you're told if a file has more), pages up to about A1, images up to 25 megapixels, 300 labels per print.

**Sharp (text)** suits text, QR codes and logos; **Photo (dots)** turns greys
and photos into a dot pattern.

**Pages that don't match the label** (e.g. A4) are never resized silently.
Stickerbox asks, with a preview of each choice:

- **Remove empty margins and fit to label** *(recommended)*
- **Scale whole page to fit** — margins included, so everything gets smaller
- **Print at actual size** — no scaling; only the top-left part that fits

**Turn page** can rotate pages (*Automatic* turns them when that fits better).
With several pages, apply the choice to all or decide page by page.
**Skip this file** leaves that file out. **Fit options…** reopens the question.

## Designing a label

Open **Design**. The white area is the label at the printer's real
resolution, in pure black and white — exactly what prints.

- **Add**: Text, QR code, Image, Box, Line.
- **Move** by dragging; **resize** with the round handle at the bottom right.
- **Edit** the selected item in the panel (on a phone: below the label). Sizes are in mm; **Snap to 0.5 mm** keeps things tidy.
- **Center ↔ / ↕**, **Duplicate**, **Delete**; **Layers** sets which item is on top.
- **Undo / Redo** (Ctrl+Z / Ctrl+Y).

Text: font, size (pt), bold, italic, alignment, and **Shrink to fit**; text
and images rotate in 90° steps. If a QR code is too small for its content, the
app warns you — make it bigger or shorten the content. Pictures larger than
the label ask whether to fit them or keep their size.

On 50 mm wide rolls, **red stripes** mark the 1 mm per side the printhead
can't reach.

Your current design is kept in this browser until you start a new one.

| Keys (computer) | Does |
|---|---|
| Arrow keys | Move 1 dot (Shift: 1 mm) |
| Delete / Backspace | Delete |
| Ctrl+D | Duplicate |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Esc | Deselect |

## Counting numbers {N}

Type `{N}` in a text or QR code; it becomes a number when printing.

| You type | Prints |
|---|---|
| `Test {N}` | Test 1, Test 2, … |
| `Spool #{N:3}` | Spool #001, #002, … (3 = digits) |
| QR content `spool-{N}` | a different QR code per label |

The print bar then shows **Numbers … to …**: one label per number, times
**Copies**. Up to 300 labels per print.

## Templates

**Save** stores the design under a name on the server — every device sees it.
**Save as new** makes a copy, **Open** lists templates with previews,
**Delete** removes one for everyone, **New** starts empty. A template
remembers its label size.

**Export and import.** In **Open**, **Export all** (or **Export** on one
template) downloads a file with the templates — to keep as a backup or to
move them to another Stickerbox. **Import…** reads such a file and first
shows what's in it: new templates, ones that are already here unchanged (left
out), ones that can't be used. If an imported template has the name of an
existing one but a different design, you choose: **Keep both** (the imported
one gets a number, e.g. "Shelf label (2)"), **Replace existing** or **Skip
those**. Nothing is overwritten without asking.

## Settings

### This device

Only for the browser you're using:

| Setting | Choices |
|---|---|
| Appearance | System, Light, Dark |
| Batch print starts in | Sharp (text) or Photo (dots) |
| Designer | Snap to 0.5 mm on/off |

**Reset this device** restores the defaults.

### Print darkness (shared)

How dark everything from Stickerbox prints: **1** (light) to **15** (dark),
or **Printer default** (8).

To find the best value: choose the roll size and press **Print darkness
test**. One label comes out with numbered strips at different darkness levels
around the current one. Compare the black patches and the thin lines, then
set the number of the best strip. Judge the middle of each patch.

### Label sizes and print direction (shared)

Each label size needs calibrating **once**:

1. Load that roll and press **Test print** for its size.
2. Hold the label the way you read it. It's right when the **arrow points up**, **L** is left and **R** right, and the **frame is complete**.
3. Otherwise pick another **print direction** (0°, 90°, 180°, 270°) and test again.

Crossed-out directions would be wider than the printhead. **Add size** adds a
roll size (width × height as you read the label).

### Home Assistant (shared)

Stickerbox can reach the printer through Home Assistant's Bluetooth, so the
printer only has to be near an ESPHome Bluetooth proxy. This card shows
whether that is set up, by whom (the Home Assistant integration, or this
page), which Home Assistant it uses and whether it works (the last error,
or when it last connected). *Turn off* goes back to the server's own
Bluetooth.

Such a printer is only connected around prints. In between, the
status says when it was *last seen*. Once Home Assistant stops hearing the
printer, which takes some minutes after you switch it off, it shows as off.
Nothing has to be restarted when it's back on. Just print: Stickerbox connects then, and if the printer is off the
print waits.

The easy way to set it up is from Home Assistant: add the Stickerbox
integration there and let it hand over its bridge key. *Set up by hand*
takes Home Assistant's address and the bridge key the integration shows.
The key lets Stickerbox reach label printers through Home Assistant and
nothing else there; Stickerbox never shows it again once saved.

## Printing from the print dialog (deprecated)

**Deprecated:** this still works, but it isn't needed any more — upload the
PDF or image in Stickerbox instead (**Batch print**, see [Printing PDFs](#printing-pdfs-batch-print)). That way the print goes
through the queue, shows a picture of each label, checks the size and needs
the login. Printing from the print dialog gets no new features and may be
removed in a later version.

It is off on new installs; `install.sh --printing network` switches it on.
Then the printer also appears in normal print dialogs. Add it once on each
computer:

- **Windows**: Settings → Bluetooth & devices → Printers & scanners → **Add
  device**. It usually shows up by itself; otherwise choose "The printer that
  I want isn't listed" → "Select a shared printer by name" and enter
  `http://labels.local:8631/ipp/print/<name>` (the printer's name is on
  the server's page at port 8631). Windows only offers A4 and Letter for it:
  choose **A4**, print at **100 %**, turn off **headers and footers** in
  browsers — the printer server finds the content and fits it onto the label.
- **Mac, Linux** (not tested yet): it should show up under Printers (AirPrint /
  driverless); add it there, or by the address above.
- **Phones** (not tested yet): iPhone (AirPrint) and Android may list it in
  the share sheet's Print option. Stickerbox in the browser is easier.

The printer pairs with the server by itself over Bluetooth — there's nothing
to pair on your computer or phone. Stickerbox gives better results than the
print dialog. Programs such as Home Assistant print through Stickerbox
with a key (see the technical reference, *Printing from scripts and Home
Assistant*).

## On your phone's home screen

iPhone: open Stickerbox in Safari → Share → **Add to Home Screen**.
Android: Chrome menu → **Add to Home screen** / **Install app**. If an old
shortcut shows a letter instead of the logo, the phone kept an old icon:
remove the shortcut, on iPhone also clear the site's data (Settings → Apps →
Safari → Advanced → Website Data → find the site → delete), then add it again.

## Several printers

Not tested with real printers yet: so far only one printer has been used,
and several printers only against simulated ones in the tests.

Every label printer that's switched on near the server when the printer
service starts is found and paired by itself. To add one: switch it on near the server and run
`stickerbox-admin printer add` on the server (or ask whoever set it up).
`stickerbox-admin printer remove <name>` stops using one; `printer rename
<name> "Office"` gives it a friendlier name.

**Settings → Printers** (shared by all devices) chooses how prints are shared out:

- **Per printer**: each phone or computer prints to the printer chosen in the
  printer box at the top — every device remembers its own. The printers work
  at the same time.
- **Shared**: there's no printer box; each print goes to a free printer whose
  roll fits the label size. A long print is handed out a few labels at a time
  (**A printer takes**: up to 5 labels by default, or whole prints), so two
  printers with the same roll share it; with only one such printer it goes
  whole.

**Roll size.** Most rolls tell the printer their size. For a roll that
doesn't, the card says **Roll size unknown** — tap **It's 40 × 30 mm** (or
the right size). In the shared queue such a printer gets nothing until you do.
The confirmed size is forgotten when the lid is opened, the roll runs out or
the printer is off, since a new roll may be in then — confirm it again after
changing the roll.

A print that no printer can take waits in the queue and says why, e.g.
"Waiting for a printer with a 50 × 80 mm roll". The queue shows which printer
a print is on.

## Printer details

The status bar shows the loaded roll and how many **labels are left** on it,
e.g. "40 × 30 mm loaded · 235 left". **Settings → Printer** shows more
(with several printers, pick one in the card's heading): the
labels left with a bar, the **battery** (OK, Low — charge soon, or On USB
power), the roll's size and gap, its **product number** and **roll ID** (read
from the roll's tag), and the firmware. Changing the roll is noted in the log.

The printer only tells "battery low" or "on USB power" — it has no battery
percentage, so none is shown.

If a print needs more labels than are left on the roll (counting the prints
already waiting), Stickerbox asks first. You can print anyway: when the roll
runs out, printing waits for a new roll and then continues where it stopped.

## The log

**Queue → Log** (or **Settings → Printer → Show log**) shows what happened,
newest at the bottom, updating live: what Stickerbox did (queued, sent,
printed, failed, settings changed, uploads) and what the printer service
reports (each label run, interruptions, resuming). **Problems** shows only
warnings and errors. **Copy** or **Download** the lines to send them to
someone helping you.

The printer's lines start when the printer service last started; older ones
are in the system journal on the server.

## The print queue

Everything you print goes into the **Queue** tab first and prints from there,
one after the other. The number on the tab shows how many prints are waiting
or printing (orange: the queue is paused).

Each print shows a **picture of its label** — exactly what will print. A
small number like **+2** means it has more different labels; tap the picture
to see them all.

- **Printer off, or prints added faster than it prints?** They wait in the
  queue and go out by themselves, in order, once the printer is ready — even
  after the server restarted. Prints of the same label size that wait
  together are printed **in one go**, without the pause between prints (the
  queue shows "one run with N other prints"). After switching the printer
  on, it can take up to half a minute until printing starts.
- If the printer service is restarted while a print is going out (e.g. an
  update), that print is marked **interrupted** — press **Retry**. Labels that
  had already come out may then print again.
- Cancelling a print that runs together with others removes only that
  print: the run stops for a moment — just like when the lid is opened — and
  continues with the others. A blank label comes out first, pushing out the
  half-printed one; throw both away. A few seconds later the queue says
  whether the cancelled print's labels had already come out ("Already printed
  when you cancelled", or "1 of its 2 labels had already printed"). If the
  printer service isn't answering at that moment, the cancel is refused and
  nothing changes — try again shortly.
- **↑ / ↓ / Print next** change the order of prints that haven't started.
- **Cancel** removes a waiting print, or stops one that is printing (labels
  already out stay printed). It always asks first and shows the label, so you
  can check it's the right one. Like above, if the printer service doesn't
  answer, nothing is cancelled and you're told so; a print that is just being
  sent shows **Cancelling…** and stops right after.
- **Pause queue** lets the current print finish and holds the rest until you
  press **Resume queue**.
- **Finished** prints stay listed for a day: **Print again** repeats one,
  **Retry** prints whatever was left of a failed, cancelled or interrupted one.
- Prints from other computers (from the print dialog, deprecated) appear under
  **Sent from other computers** and can be cancelled there too.

## When the printer isn't ready

Just print. The message at the bottom says what's wrong — e.g. "Waiting: Out
of labels — load a new roll" or "Printer off or out of range" — and the job
prints by itself once that's fixed (within about 30 seconds). **Cancel** drops it.

**If something happens in the middle of a print** (roll runs out, lid opened,
printer switched off or out of range), the job waits the same way and then
**continues where it stopped**: labels that already came out are not printed
again. The label that was printing at that moment is printed once more.
After an **open lid or a jam**, the printer first pushes out a **blank
label** so the half-printed one comes out and the reprint starts on a fresh
label — throw both away.

If the **printhead gets too hot** during a long print, the message says
"Printer paused — printhead cooling down"; the print continues by itself.

**Very big prints** (lots of detailed or photo labels) are sent in parts; the
message shows "part 1 of 2" and there is a short pause between the parts.

## When something goes wrong

| Problem | Try this |
|---|---|
| Status stays orange | Switch the printer on, bring it closer to the server (Bluetooth range), wait 30 s. |
| Status red / page doesn't load | The server or its services aren't running — technical reference → *Troubleshooting*. |
| Upside down / sideways / edges cut off | Redo the print direction calibration. |
| Text reads backwards (mirrored) | Not a calibration issue — technical reference → *Troubleshooting*. |
| Too light or too dark | Print darkness → **Print darkness test**, then set the best number. |
| Solid black label | Use **Sharp (text)** for PDFs. If the test print is black too: technical reference. |
| QR code won't scan | Make it bigger, shorten its content, keep a white border. |
| Job waits although the printer is on | Switch the printer off and on. Still stuck: technical reference → *Printer refuses jobs*. |
| One label printed twice, plus a blank one, after opening the lid | Normal: the half-printed label is pushed out with a blank label and printed again. If *all* labels came out again: technical reference → *Troubleshooting*. |
| A print says "Interrupted" in the queue | The printer service restarted while it printed. Check what came out, then **Retry** (prints the unfinished part again) or remove it. |
| The queue doesn't move | Paused (orange number on the tab) → **Resume queue**. Otherwise the Queue tab says what the printer is waiting for. |
| "The queue already holds 100 prints" | Cancel or wait for some in the Queue tab. |
| "Stickerbox doesn't answer to the name …" | Open it by its address (IP) or `labels.local`. Another name has to be allowed first — technical reference → *Security*. |
| "Lost track of this print" | Stickerbox itself was unreachable for a moment. The Queue tab shows what happened to the print. |
| "That upload has expired" | Uploads are kept 24 hours — upload again. |
| The login screen appears | This device was signed out (from another device, a password change, or login was switched on). Log in again. |
| "Too many failed attempts" | Wait the minutes it says; then log in with the right password. |
| A print shows **?** instead of a picture | It was queued before pictures existed; new prints have one. |

## Logging in and who can use it

Unless it was switched off when Stickerbox was installed, each phone or
computer needs the **password once**; after that it stays logged in (for
over a year of not being used). Log out under **Settings → Access → Sign out
this device**.

**Settings → Access** also shows:

- **Devices** — every logged-in phone and computer, when it was last used;
  sign one out, or all others at once (e.g. after losing a phone).
- **Change password** — every other device then has to log in again.
- **Keys for programs** — Home Assistant and other programs use a key
  instead of the password. **New key** shows it once; copy it into the
  program right away. **Revoke** stops it. A key can print and change
  settings, but can't create keys or see the devices.

Forgot the password? On the server: `stickerbox-admin password`.

After 10 wrong passwords within 10 minutes, a device has to wait until the
oldest of them is 10 minutes old. If more than 50 wrong passwords come in from
all devices together, logging in is slowed down for everyone (one try every
2 seconds) until it calms down; devices that are already logged in and
programs with keys keep working.

With **login off**, everyone on your network can use Stickerbox without a
password (the Access card then says so); it is switched on and off on the
server: `stickerbox-admin login on` or `install.sh --login on`. Keys made
while the login is off are marked "made without login" — any device could
have made them — and are revoked when the login is switched on, unless you
say there that you made them yourself.

Printing from the Windows or Mac print dialog (deprecated) goes past
Stickerbox and has no password — anyone on your network can print that way
(web pages can't) if it was switched on (`install.sh --printing network`).
New installs leave it off ("local"): then the print dialog can't reach the
printer either. Keep the server on your home or office network
and don't make it reachable from the internet. Web pages from other sites
can't print or change anything through your browser; the technical reference
(*Security*) has the details.
