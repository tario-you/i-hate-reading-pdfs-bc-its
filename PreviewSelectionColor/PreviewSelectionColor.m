#import <Cocoa/Cocoa.h>
#import <PDFKit/PDFKit.h>
#import <objc/runtime.h>

static NSString * const PSCDefaultsSuite = @"com.tario.PreviewSelectionColor";

static NSColor *PSCConfiguredSelectionColor(void) {
    NSUserDefaults *defaults = [[NSUserDefaults alloc] initWithSuiteName:PSCDefaultsSuite];
    if ([defaults objectForKey:@"red"] && [defaults objectForKey:@"green"] && [defaults objectForKey:@"blue"]) {
        CGFloat red = [defaults doubleForKey:@"red"];
        CGFloat green = [defaults doubleForKey:@"green"];
        CGFloat blue = [defaults doubleForKey:@"blue"];
        CGFloat alpha = [defaults objectForKey:@"alpha"] ? [defaults doubleForKey:@"alpha"] : 0.45;
        return [NSColor colorWithCalibratedRed:red green:green blue:blue alpha:alpha];
    }

    return [NSColor selectedTextBackgroundColor];
}

static void PSCApplySelectionColor(PDFSelection *selection) {
    if (selection == nil) {
        return;
    }

    selection.color = PSCConfiguredSelectionColor();
}

static BOOL PSCSwizzleInstanceMethod(Class cls, SEL original, SEL replacement) {
    Method originalMethod = class_getInstanceMethod(cls, original);
    Method replacementMethod = class_getInstanceMethod(cls, replacement);
    if (!originalMethod || !replacementMethod) {
        NSLog(@"[PreviewSelectionColor] Could not swizzle %@ on %@", NSStringFromSelector(original), cls);
        return NO;
    }

    method_exchangeImplementations(originalMethod, replacementMethod);
    return YES;
}

@interface PreviewSelectionColor : NSObject
@end

@interface PDFSelection (PreviewSelectionColor)
- (void)psc_drawForPage:(PDFPage *)page active:(BOOL)active;
- (void)psc_drawForPage:(PDFPage *)page withBox:(PDFDisplayBox)box active:(BOOL)active;
@end

@interface PDFView (PreviewSelectionColor)
- (void)psc_setCurrentSelection:(PDFSelection *)selection;
- (void)psc_setCurrentSelection:(PDFSelection *)selection animate:(BOOL)animate;
@end

@implementation PreviewSelectionColor

+ (void)install {
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        PSCSwizzleInstanceMethod([PDFSelection class],
                                 @selector(drawForPage:active:),
                                 @selector(psc_drawForPage:active:));
        PSCSwizzleInstanceMethod([PDFSelection class],
                                 @selector(drawForPage:withBox:active:),
                                 @selector(psc_drawForPage:withBox:active:));
        PSCSwizzleInstanceMethod([PDFView class],
                                 @selector(setCurrentSelection:),
                                 @selector(psc_setCurrentSelection:));
        PSCSwizzleInstanceMethod([PDFView class],
                                 @selector(setCurrentSelection:animate:),
                                 @selector(psc_setCurrentSelection:animate:));

        [[NSNotificationCenter defaultCenter] addObserverForName:PDFViewSelectionChangedNotification
                                                          object:nil
                                                           queue:[NSOperationQueue mainQueue]
                                                      usingBlock:^(NSNotification *notification) {
            id object = notification.object;
            if ([object isKindOfClass:[PDFView class]]) {
                PSCApplySelectionColor(((PDFView *)object).currentSelection);
                [(PDFView *)object setNeedsDisplay:YES];
            }
        }];

        NSLog(@"[PreviewSelectionColor] Installed");
    });
}

@end

@implementation PDFSelection (PreviewSelectionColor)

- (void)psc_drawForPage:(PDFPage *)page active:(BOOL)active {
    PSCApplySelectionColor(self);
    [self psc_drawForPage:page active:active];
}

- (void)psc_drawForPage:(PDFPage *)page withBox:(PDFDisplayBox)box active:(BOOL)active {
    PSCApplySelectionColor(self);
    [self psc_drawForPage:page withBox:box active:active];
}

@end

@implementation PDFView (PreviewSelectionColor)

- (void)psc_setCurrentSelection:(PDFSelection *)selection {
    PSCApplySelectionColor(selection);
    [self psc_setCurrentSelection:selection];
}

- (void)psc_setCurrentSelection:(PDFSelection *)selection animate:(BOOL)animate {
    PSCApplySelectionColor(selection);
    [self psc_setCurrentSelection:selection animate:animate];
}

@end
