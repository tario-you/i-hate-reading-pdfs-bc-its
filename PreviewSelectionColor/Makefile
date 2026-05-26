BUNDLE_NAME := PreviewSelectionColor
BUILD_DIR := build
BUNDLE := $(BUILD_DIR)/$(BUNDLE_NAME).bundle
SDK := $(shell xcrun --sdk macosx --show-sdk-path)

.PHONY: all clean install

all: $(BUNDLE)

$(BUNDLE): PreviewSelectionColor.m Info.plist
	mkdir -p "$(BUNDLE)/Contents/MacOS"
	cp Info.plist "$(BUNDLE)/Contents/Info.plist"
	clang -bundle -fobjc-arc -Wall -Wextra -isysroot "$(SDK)" \
		-mmacosx-version-min=15.0 \
		-framework Cocoa -framework PDFKit \
		PreviewSelectionColor.m \
		-o "$(BUNDLE)/Contents/MacOS/$(BUNDLE_NAME)"
	codesign --force --sign - "$(BUNDLE)"

install: $(BUNDLE)
	mkdir -p "$$HOME/Library/Application Support/MacEnhance/Plugins"
	rm -rf "$$HOME/Library/Application Support/MacEnhance/Plugins/$(BUNDLE_NAME).bundle"
	cp -R "$(BUNDLE)" "$$HOME/Library/Application Support/MacEnhance/Plugins/"

clean:
	rm -rf "$(BUILD_DIR)"
