# PreviewSelectionColor

MacForge/SIMBL plugin that forces Preview PDF selections to use one color for both focused and unfocused windows.

## Build

```bash
make -C PreviewSelectionColor
```

## Install

Requires MacForge-style plugin injection into Preview. On modern macOS, that typically means disabling SIP/library validation. After MacForge is set up:

```bash
make -C PreviewSelectionColor install
killall Preview
```

Then reopen the PDF in Preview.

## Custom Color

By default the plugin uses macOS's active selected text background color. To force a custom translucent blue:

```bash
defaults write com.tario.PreviewSelectionColor red -float 0.25
defaults write com.tario.PreviewSelectionColor green -float 0.55
defaults write com.tario.PreviewSelectionColor blue -float 1.0
defaults write com.tario.PreviewSelectionColor alpha -float 0.50
killall Preview
```
