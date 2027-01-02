# Changelog

## 1.3.0-beta.2

- The app no longer has to be restarted when the printer was off: it finds
  the printer once it's switched on, also the first time.
- A printer that is switched off shows as off after some minutes, when Home
  Assistant no longer hears it. Before, it stayed online until the next
  print.
- Between prints the status says when the printer was last seen.
- Use it with integration 0.4.1 or newer. Older ones may refuse Stickerbox
  after a number of connections, until Home Assistant restarts.

## 1.3.0-beta.1

- First version of the app. Stickerbox itself is described in the
  [project's changelog](https://github.com/matsck/stickerbox/blob/main/CHANGELOG.md).
