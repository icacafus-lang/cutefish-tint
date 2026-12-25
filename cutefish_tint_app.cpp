// Icon Tint: tinted icons for Cutefish, as a native cutefish-toolkit app.
//
// The window is here; the drawing and the theme are the Python files beside
// it, run as one helper process that takes a JSON request per line.

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <map>
#include <memory>
#include <string>
#include <unistd.h>
#include <vector>

#include "base/dbus.h"
#include "base/json.h"
#include "base/process.h"
#include "base/timer.h"
#include "ui/application.h"
#include "ui/button.h"
#include "ui/check_box.h"
#include "ui/color_mixer.h"
#include "ui/color_provider.h"
#include "ui/dialog_window.h"
#include "ui/header_backdrop.h"
#include "ui/header_button.h"
#include "ui/header_button_group.h"
#include "ui/image.h"
#include "ui/keys.h"
#include "ui/label.h"
#include "ui/layout.h"
#include "ui/menu.h"
#include "ui/painter.h"
#include "ui/scroll_bar.h"
#include "ui/scroll_view.h"
#include "ui/search_field.h"
#include "ui/segmented_control.h"
#include "ui/slider.h"
#include "ui/switch.h"
#include "ui/text_field.h"
#include "ui/theme.h"
#include "ui/view.h"
#include "ui/window.h"
#include "ui/window_controls.h"
#include "ui/window_header.h"

using namespace cutefish::ui;
namespace json = cutefish::base::json;

namespace {

ColorRecipe themeText(double alpha)
{
    return ColorRecipe([alpha](const ColorProvider&) { return Theme::current().text.withAlpha(alpha); });
}

// ------------------------------------------------------------ pieces

class Card : public Column
{
public:
    Card()
    {
        setMargins(Margins::all(14));
        setSpacing(10);
        setLayoutHints({.fillWidth = true});
    }

protected:
    void paint(Painter& painter) override
    {
        painter.fillRoundedRect(localRect(), 14, Theme::current().text.withAlpha(0.045), Corners::Continuous);
    }
};

class Separator : public View
{
public:
    Separator() { setLayoutHints({.fillWidth = true}); }
    SizeF sizeHint() const override { return {0, 1}; }

protected:
    void paint(Painter& painter) override
    {
        painter.drawHorizontalLine(0, 0, geometry().width, Theme::current().text.withAlpha(0.1));
    }
};

// Anything that is picked with a click, Space or Enter.
class Choice : public View
{
public:
    std::function<void()> onClicked;

    bool acceptsPointer() const override { return true; }
    bool acceptsFocus() const override { return true; }
    bool selected() const { return m_selected; }
    void setSelected(bool selected)
    {
        m_selected = selected;
        requestPaint();
    }

protected:
    void pointerRelease(const PointerEvent& event) override
    {
        if (localRect().contains(event.position) && onClicked)
            onClicked();
    }
    bool keyPress(const KeyEvent& event) override
    {
        if ((event.key != key::Space && event.key != key::Return) || !onClicked)
            return false;
        onClicked();
        return true;
    }
    void focusIn(FocusReason) override { requestPaint(); }
    void focusOut() override { requestPaint(); }

private:
    bool m_selected = false;
};

// One of the style pictures, with its name under it.
class StyleTile : public Choice
{
public:
    explicit StyleTile(std::string text)
    {
        m_label = addChild<Label>(std::move(text));
        m_label->setTextAlignment(Label::TextAlignment::Center);
        m_label->setFontSize(Theme::current().smallFontSize() + 1);
    }

    void setImage(Image image)
    {
        m_image = std::move(image);
        requestPaint();
    }

    SizeF sizeHint() const override { return {70, 82}; }

protected:
    void layout() override { m_label->setGeometry({0, 62, geometry().width, 18}); }

    void paint(Painter& painter) override
    {
        const RectF picture{(geometry().width - 56) / 2, 2, 56, 56};
        if (selected() || hasVisibleFocus())
            painter.strokeRoundedRect({picture.x - 1, picture.y - 1, picture.width + 2, picture.height + 2}, 17,
                                      Theme::current().highlight, 3, Corners::Continuous);
        if (!m_image.isNull())
            painter.drawImage(m_image, picture);
    }

private:
    Label* m_label = nullptr;
    Image m_image;
};

// One line of the app list: the app's icon and name, and a plus if it can be added.
class AppRow : public Choice
{
public:
    AppRow()
    {
        m_label = addChild<Label>("");
        m_label->setElide(Label::Elide::Right);
        setLayoutHints({.fillWidth = true});
    }

    void setText(const std::string& text) { m_label->setText(text); }

    void setImage(Image image)
    {
        m_image = std::move(image);
        requestPaint();
    }

    void setAddable(bool addable) { m_addable = addable; }

    SizeF sizeHint() const override { return {200, 34}; }

protected:
    void layout() override { m_label->setGeometry({40, 10, geometry().width - (m_addable ? 66 : 48), 18}); }  // 10, not 8: level with the icon

    void paint(Painter& painter) override
    {
        if (selected() || hasVisibleFocus())
            painter.fillRoundedRect(localRect(), 10, Theme::current().text.withAlpha(0.14), Corners::Continuous);
        if (!m_image.isNull())
            painter.drawImage(m_image, {8, 5, 24, 24});
        if (!m_addable)
            return;
        const double x = geometry().width - 17, y = geometry().height / 2;
        const auto color = Theme::current().text.withAlpha(0.5);
        painter.fillRoundedRect({x - 5, y - 0.75, 10, 1.5}, 0.75, color, Corners::Continuous);
        painter.fillRoundedRect({x - 0.75, y - 5, 1.5, 10}, 0.75, color, Corners::Continuous);
    }

private:
    Label* m_label = nullptr;
    Image m_image;
    bool m_addable = false;
};

class ColorDot : public Choice
{
public:
    ColorDot(Color color, std::string name)
        : m_color(color)
    {
        setToolTip(std::move(name));
    }

    void setImage(Image image)
    {
        m_image = std::move(image);
        requestPaint();
    }

    SizeF sizeHint() const override { return {28, 28}; }

protected:
    void paint(Painter& painter) override
    {
        const RectF dot{4, 4, 20, 20};
        if (!m_image.isNull())
            painter.drawImage(m_image, dot);
        else
            painter.fillEllipse(dot, m_color);
        if (selected() || hasVisibleFocus())
            painter.strokeRoundedRect({1, 1, 26, 26}, 13, Theme::current().highlight, 2);
    }

private:
    Color m_color;
    Image m_image;
};

// Puts one setting back to what it was out of the box.
class ResetButton : public Choice
{
public:
    explicit ResetButton(const char* what)
    {
        setToolTip(std::string("Reset ") + what);
        m_label = addChild<Label>("\u21ba");
        m_label->setFontSize(Theme::current().smallFontSize() + 5);
        m_label->setTextAlignment(Label::TextAlignment::Center);
        m_label->setVerticallyCentered(true);
    }

    // Dimmed while there is nothing to reset.
    void setChanged(bool changed)
    {
        setEnabled(changed);
        setOpacity(changed ? 1 : 0.25);
    }

    SizeF sizeHint() const override { return {24, 24}; }

protected:
    void layout() override { m_label->setGeometry(localRect()); }

    void paint(Painter& painter) override
    {
        if (hasVisibleFocus())
            painter.strokeRoundedRect({1, 1, 22, 22}, 11, Theme::current().highlight, 2);
    }

private:
    Label* m_label = nullptr;
};

// Hue, saturation and value, each from 0 to 1.
struct Hsv
{
    double h = 0, s = 0, v = 0;
};

uint32_t toRgb(const Hsv& c)
{
    const auto channel = [&c](double n) {
        const double k = std::fmod(n + c.h * 6, 6.0);
        return uint32_t(std::lround(255 * c.v * (1 - c.s * std::clamp(std::min(k, 4 - k), 0.0, 1.0))));
    };
    return channel(5) << 16 | channel(3) << 8 | channel(1);
}

Hsv toHsv(uint32_t rgb)
{
    const double r = (rgb >> 16 & 255) / 255.0, g = (rgb >> 8 & 255) / 255.0, b = (rgb & 255) / 255.0;
    const double high = std::max({r, g, b}), span = high - std::min({r, g, b});
    double h = 0;
    if (span > 0)
        h = high == r ? (g - b) / span : high == g ? (b - r) / span + 2 : (r - g) / span + 4;
    return {std::fmod(h / 6 + 1, 1.0), high > 0 ? span / high : 0, high};
}

std::string hexName(uint32_t color)
{
    char text[8];
    std::snprintf(text, sizeof(text), "#%06x", color);
    return text;
}

// The colour square with the hue bar under it, and the colour picked.
class ColorPicker : public View
{
public:
    std::function<void(const std::string&)> onPicked;

    explicit ColorPicker(uint32_t color)
        : m_color(toHsv(color))
    {
        setLayoutHints({.fillWidth = true});
    }

    SizeF sizeHint() const override { return {260, 246}; }
    bool acceptsPointer() const override { return true; }

protected:
    void pointerPress(const PointerEvent& event) override
    {
        m_dragging = square().contains(event.position) ? 1 : event.position.y >= hueBar().y - 6
                && event.position.y <= hueBar().bottom() + 6 ? 2 : 0;
        drag(event.position);
    }
    void pointerMove(const PointerEvent& event) override { drag(event.position); }
    void pointerRelease(const PointerEvent&) override { m_dragging = 0; }

    void paint(Painter& painter) override
    {
        const Color white = Color::rgb(0xFFFFFF), black = Color::rgb(0x000000);
        const RectF field = square(), bar = hueBar();

        const Color pure = Color::rgb(toRgb({m_color.h, 1, 1}));
        painter.fillRoundedRect(field, 8, LinearGradient{{field.x, field.y}, {field.x + field.width, field.y},
                                                         {{0, white}, {1, pure}}});
        painter.fillRoundedRect(field, 8, LinearGradient::vertical(field, black.withAlpha(0), black));

        LinearGradient hues{{bar.x, bar.y}, {bar.x + bar.width, bar.y}, {}};
        for (int i = 0; i <= 6; ++i)
            hues.stops.push_back({i / 6.0f, Color::rgb(toRgb({(i % 6) / 6.0, 1, 1}))});
        painter.fillRoundedRect(bar, bar.height / 2, hues);

        knob(painter, field.x + m_color.s * field.width, field.y + (1 - m_color.v) * field.height);
        knob(painter, bar.x + m_color.h * bar.width, bar.y + bar.height / 2);

        painter.fillRoundedRect({0, 222, geometry().width, 24}, 8, Color::rgb(toRgb(m_color)));
    }

private:
    RectF square() const { return {0, 0, geometry().width, 180}; }
    RectF hueBar() const { return {0, 194, geometry().width, 14}; }

    static void knob(Painter& painter, double x, double y)
    {
        painter.strokeRoundedRect({x - 8, y - 8, 16, 16}, 8, Color::rgb(0x000000).withAlpha(0.45), 4);
        painter.strokeRoundedRect({x - 7, y - 7, 14, 14}, 7, Color::rgb(0xFFFFFF), 2);
    }

    void drag(PointF at)
    {
        if (!m_dragging || geometry().width <= 0)
            return;
        const double x = std::clamp(double(at.x) / geometry().width, 0.0, 1.0);
        if (m_dragging == 1) {
            m_color.s = x;
            m_color.v = 1 - std::clamp(double(at.y) / square().height, 0.0, 1.0);
        } else {
            m_color.h = x;
        }
        requestPaint();
        if (onPicked)
            onPicked(hexName(toRgb(m_color)));
    }

    Hsv m_color;
    int m_dragging = 0;
};

// A few of your icons on your wallpaper.
class PreviewCard : public View
{
public:
    PreviewCard() { setLayoutHints({.fillWidth = true}); }

    void setWallpaper(Image image)
    {
        m_wallpaper = std::move(image);
        requestPaint();
    }

    void setIcons(std::vector<Image> icons)
    {
        m_icons = std::move(icons);
        requestPaint();
    }

    SizeF sizeHint() const override { return {0, 148}; }

protected:
    void paint(Painter& painter) override
    {
        const RectF area = localRect();
        painter.save();
        painter.clipRoundedRect(area, 14, Corners::Continuous);
        if (m_wallpaper.isNull()) {
            painter.fillRect(area, Color::rgb(0x5B7A99));
        } else {
            const double scale = std::max(area.width / m_wallpaper.width(), area.height / m_wallpaper.height());
            const double width = m_wallpaper.width() * scale, height = m_wallpaper.height() * scale;
            painter.drawImage(m_wallpaper, {(area.width - width) / 2, (area.height - height) / 2, width, height});
        }
        constexpr double size = 72, gap = 24;
        double x = (area.width - m_icons.size() * (size + gap) + gap) / 2;
        for (const Image& icon : m_icons) {
            painter.drawImage(icon, {x, (area.height - size) / 2, size, size});
            x += size + gap;
        }
        painter.restore();
    }

private:
    std::vector<Image> m_icons;
    Image m_wallpaper;
};

// The page fills this; the frosted bar and the window header lie over its top,
// so what scrolls underneath shows blurred, as in Cutefish's Settings.
class FrostedPage : public View
{
public:
    static constexpr double kHeader = 46;

    FrostedPage()
    {
        setLayoutHints({.fillWidth = true, .fillHeight = true});
        m_scroll = addChild<ScrollView>();
        m_backdrop = addChild<HeaderBackdrop>(m_scroll);  // added last, so it is above
        // The scroll bar starts under the bar, not behind it.
        m_scroll->setVerticalBarPadding(kHeader + ScrollBar::inset, ScrollBar::inset);
    }

    ScrollView* scroll() const { return m_scroll; }

protected:
    void layout() override
    {
        m_scroll->setGeometry({0, 0, geometry().width, geometry().height});
        m_backdrop->setGeometry({0, 0, geometry().width, kHeader});
    }

private:
    ScrollView* m_scroll = nullptr;
    HeaderBackdrop* m_backdrop = nullptr;
};

// ------------------------------------------------------------ the app

struct Preset
{
    const char* name;
    const char* value;
    uint32_t color;
};

constexpr Preset kPresets[] = {
    {"Wallpaper", "wallpaper", 0},  {"Blue", "#0a84ff", 0x0A84FF},   {"Purple", "#9b4dca", 0x9B4DCA},
    {"Pink", "#f74f9e", 0xF74F9E},  {"Red", "#e0383e", 0xE0383E},    {"Orange", "#f7821b", 0xF7821B},
    {"Yellow", "#fcb827", 0xFCB827}, {"Green", "#62ba46", 0x62BA46}, {"Graphite", "#8e8e93", 0x8E8E93},
};

struct Settings
{
    std::string style = "tinted";
    std::string mode = "auto";
    std::string lightStyle = "colour";
    std::string color = "wallpaper";
    std::string glint = "on";
    std::string depth = "on";
    double strength = 1, padding = 0.0625, radius = 0.355, shine = 0.5;

    json::Value toJson() const
    {
        return json::Value::object({{"style", style}, {"mode", mode}, {"light_style", lightStyle},
                                    {"color", color}, {"glint", glint}, {"depth", depth}, {"strength", strength},
                                    {"padding", padding}, {"radius", radius}, {"shine", shine}});
    }
};

// + and - on the plate Settings uses for back and forward. The toolkit has no
// glyph for either in this style, so the two signs are drawn here.
class AddRemoveButtons : public HeaderButtonGroup
{
public:
    AddRemoveButtons()
        : add(addButton(""))
        , remove(addButton(""))
    {
    }

    HeaderButton* const add;
    HeaderButton* const remove;

protected:
    void paint(Painter& painter) override
    {
        HeaderButtonGroup::paint(painter);  // the plate and its divider
        const Window* window = this->window();
        const bool dark = window ? window->headerDarkMode() : Theme::current().darkMode;
        const Color ink = dark ? Color::rgb(0xFFFFFF) : Color::rgb(0x0C0C0C);
        for (const HeaderButton* button : {add, remove}) {
            const RectF box = button->geometry();
            const double x = box.x + box.width / 2, y = box.y + box.height / 2;
            const double alpha = !button->isEnabled() ? 0.35 : window && window->isActive() ? 1.0 : 0.5;
            const Color color = ink.withAlpha(alpha);
            painter.fillRoundedRect({x - 5.5, y - 0.6, 11, 1.2}, 0.6, color);
            if (button == add) {  // two halves, so the middle is not painted twice
                painter.fillRoundedRect({x - 0.6, y - 5.5, 1.2, 4.9}, 0.6, color);
                painter.fillRoundedRect({x - 0.6, y + 0.6, 1.2, 4.9}, 0.6, color);
            }
        }
    }
};

// The header's own part: the buttons at the sidebar's right edge and the page
// title, both lined up with the window buttons as in Settings.
class HeaderBar : public View
{
public:
    explicit HeaderBar(double sidebar)
        : m_sidebar(sidebar)
    {
        buttons = addChild<AddRemoveButtons>();
        m_title = addChild<Label>("Icon Tint");
        m_title->setWeight(700);
        m_title->setVerticallyCentered(true);
    }

    AddRemoveButtons* buttons = nullptr;

protected:
    void layout() override
    {
        const SizeF plate = buttons->sizeHint();
        const double top = static_cast<const WindowHeader*>(parent())->buttonsTop()
            - (plate.height - window_controls::kButton) / 2;
        // The plate keeps its top margin from the sidebar's edge too.
        buttons->setGeometry({m_sidebar - plate.width - top, top, plate.width, plate.height});
        m_title->setGeometry({m_sidebar + 20, top, std::max(0.0, geometry().width - m_sidebar - 40), plate.height});
    }

private:
    double m_sidebar;
    Label* m_title = nullptr;
};

// The app list's full-height pane. It is see-through, and the compositor blurs
// what is behind the window there, as in Settings.
class SidebarPane : public Column
{
protected:
    void paint(Painter& painter) override
    {
        const ColorRecipe base = Theme::current().darkMode ? lighter(ColorId::Background, 1.5)
                                                           : darker(ColorId::Background, 1.05);
        painter.fillRect(localRect(), withAlpha(base, 0.7).resolve());
        painter.fillRect({geometry().width - 1, 0, 1, geometry().height}, Theme::current().text.withAlpha(0.1));
    }
};

// The page's side. The window is translucent for the sidebar, so this is solid.
class ContentPane : public Column
{
protected:
    void paint(Painter& painter) override { painter.fillRect(localRect(), Theme::current().background); }
};

// Sidebar on the left, page on the right, one title bar over both, so the
// window buttons sit at the top of the sidebar.
class Shell : public View
{
public:
    static constexpr double kSidebar = 250;

    Shell()
    {
        setLayoutHints({.fillWidth = true, .fillHeight = true});
        m_sidebar = addChild<SidebarPane>();
        m_content = addChild<ContentPane>();
        m_header = addChild<WindowHeader>(FrostedPage::kHeader);
    }

    Column* sidebar() const { return m_sidebar; }
    Column* content() const { return m_content; }
    WindowHeader* header() const { return m_header; }

    // Makes the window see-through and asks for the blur behind the sidebar.
    void updateBackground()
    {
        Window* window = this->window();
        if (!window)
            return;
        window->setBackgroundColor(color(window->isActive() ? ColorId::TranslucentWindowBackground
                                                            : ColorId::TranslucentWindowBackgroundInactive));
        // Past the edge by the corner radius; the solid page hides the overlap.
        const double radius = Theme::current().windowRadius;
        window->setBackgroundBlur({0, 0, std::min(double(geometry().width), kSidebar + radius), geometry().height},
                                  radius);
    }

protected:
    void layout() override
    {
        m_sidebar->setGeometry({0, 0, kSidebar, geometry().height});
        m_content->setGeometry({kSidebar, 0, geometry().width - kSidebar, geometry().height});
        m_header->setGeometry({0, 0, geometry().width, FrostedPage::kHeader});
        updateBackground();
    }

private:
    SidebarPane* m_sidebar = nullptr;
    ContentPane* m_content = nullptr;
    WindowHeader* m_header = nullptr;
};

class AppearanceApp
{
public:
    AppearanceApp(Application& application, std::string directory)
        : m_helper(&application.loop())
        , m_reload(&application.loop())
        , m_directory(std::move(directory))
    {
        build();
        buildMenu(application);
        updateMenu();
    }

    Menu* menu() { return &m_menu; }
    void applyFromKeyboard()
    {
        if (!m_busy)
            apply();
    }

    std::unique_ptr<View> takeRoot() { return std::move(m_root); }
    // The window the popups open over.
    void setWindow(Window* window) { m_window = window; }
    ConfirmDialog* popup() const { return m_popup.get(); }
    bool idle() const { return m_replies.empty(); }
    const Settings& settings() const { return m_settings; }
    std::string status() const { return m_status->text(); }

    void start()
    {
        m_helper.setStandardInputOpen(true);
        m_helper.setStandardErrorForwarded(true);
        m_helper.onStandardOutput = [this](std::string_view text) { read(text); };
        m_helper.onFinished = [this](int, bool) {
            m_replies.clear();
            say("The helper stopped. Start the app from a terminal to see why.");
        };
        if (!m_helper.start("/usr/bin/python3", {"-B", m_directory + "/cutefish_tint_service.py"})) {
            say("Could not start python3.");
            return;
        }
        loadState();
        watchWallpaper();
    }

private:
    using Reply = std::function<void(const json::Value&)>;

    // ---------------------------------------------------- following the wallpaper

    // Cutefish signals a change of wallpaper or background colour; the
    // preview and the wallpaper tint are then read again.
    void watchWallpaper()
    {
        m_reload.setSingleShot(true);
        m_reload.setInterval(std::chrono::milliseconds(300)); // several signals, one reload
        m_reload.onTimeout = [this] {
            if (m_busy)
                m_reload.start(); // try again once the work is done
            else
                loadState();
        };
        cutefish::base::dbus::Connection* bus = cutefish::base::dbus::Connection::session();
        if (!bus)
            return;
        cutefish::base::dbus::MatchRule rule;
        rule.path = "/org/cutefish/Services/Appearance";
        rule.interface = "org.cutefish.Services.Appearance";
        m_wallpaperMatch = bus->subscribe(rule, [this](const cutefish::base::dbus::Message& signal) {
            const std::string name = signal.member(); // "allpaper" fits either capital
            if (name.find("allpaper") != std::string::npos || name.find("ackground") != std::string::npos)
                m_reload.start();
        });
    }

    // ---------------------------------------------------- talking to the helper

    void send(json::Value request, Reply reply)
    {
        const int number = ++m_requests;
        request.insert("id", number);
        m_replies[number] = std::move(reply);
        m_helper.writeStandardInput(request.serialize() + "\n");
    }

    void read(std::string_view text)
    {
        m_buffer += text;
        size_t end;
        while ((end = m_buffer.find('\n')) != std::string::npos) {
            const std::string line = m_buffer.substr(0, end);
            m_buffer.erase(0, end + 1);
            const std::optional<json::Value> answer = json::Value::parse(line);
            if (!answer)
                continue;
            const auto found = m_replies.find(int((*answer)["id"].toInt(-1)));
            if (found == m_replies.end())
                continue;
            const Reply reply = found->second;
            m_replies.erase(found);
            reply(*answer);
        }
    }

    void say(const std::string& text)
    {
        m_status->setText(text);
        m_status->setToolTip(text);
    }

    bool failed(const json::Value& answer)
    {
        if (!answer.contains("error"))
            return false;
        say("Error: " + answer["error"].toString());
        return true;
    }

    void loadState()
    {
        send(json::Value::object({{"cmd", "state"}}), [this](const json::Value& answer) {
            if (failed(answer))
                return;
            const json::Value& saved = answer["settings"];
            if (!m_loaded) {
                m_settings.style = saved["style"].toString("tinted");
                m_settings.mode = saved["mode"].toString("auto");
                m_settings.lightStyle = saved["light_style"].toString("colour");
                m_settings.color = saved["color"].toString("wallpaper");
                m_settings.glint = saved["glint"].toString("on");
                m_settings.depth = saved["depth"].toString("on");
                m_settings.strength = saved["strength"].toDouble(1);
                m_settings.padding = saved["padding"].toDouble(0.0625);
                m_settings.radius = saved["radius"].toDouble(0.355);
                m_settings.shine = saved["shine"].toDouble(0.5);
                if (!answer["applied"].toBool())
                    m_settings.style = "default";
                m_loaded = true;
            }
            m_card->setWallpaper(Image::fromFile(answer["wallpaper"].toString()));
            m_dots[0]->setImage(Image::fromFile(answer["rainbow"].toString()));
            m_wallpaperDot->setImage(Image::fromFile(answer["rainbow"].toString()));
            if (m_apps.empty())
                loadApps();
            m_wallpaperTint = answer["wallpaper_tint"].toString();
            m_launchpadInstalled = answer["launchpad"]["installed"].toBool();
            m_launchpadAvailable = answer["launchpad"]["available"].toBool();
            m_launchpad->setEnabled(m_launchpadAvailable && !m_busy);
            const std::string warning = answer["warning"].toString();
            if (!warning.empty())
                say(warning);
            else if (m_status->text().empty() || m_status->text() == "Loading…")
                say(answer["applied"].toBool() ? "Your tinted icons are on." : "Showing your own icons.");
            showSettings();
            refresh();
            if (answer["custom_pack"].toBool() && !m_packWarned) {
                m_packWarned = true;  // once per launch
                warnCustomPack();
            }
        });
    }

    void warnCustomPack()
    {
        if (!m_window)
            return;
        m_packDialog = std::make_unique<DialogWindow>(m_window, "Custom icon pack detected", 360);
        Column* content = m_packDialog->setContent<Column>();
        content->setSpacing(14);
        Label* text = content->addChild<Label>(
            "You can still use your custom icons with Icon Tint, but support is experimental. "
            "Continue if you want to keep them, otherwise change the icon pack in Settings, "
            "under Appearance, Icons.");
        text->setWrap(true);
        text->setLayoutHints({.fillWidth = true});
        Button* proceed = content->addChild<Button>("Continue");
        proceed->setName("pack-continue");
        CheckBox* never = content->addChild<CheckBox>("Never show again");
        never->setName("pack-never");
        proceed->onClicked = [this, never] {
            if (never->isChecked())
                send(json::Value::object({{"cmd", "hide_pack_warning"}}),
                     [this](const json::Value& answer) { failed(answer); });
            m_packDialog->close();
        };
        m_packDialog->show();
    }

    // Only one preview is in the works at a time; the latest settings win.
    void refresh()
    {
        if (m_previewing) {
            m_again = true;
            return;
        }
        m_previewing = true;
        send(json::Value::object({{"cmd", "preview"}, {"settings", m_settings.toJson()}}),
             [this](const json::Value& answer) {
                 m_previewing = false;
                 if (!failed(answer)) {
                     std::vector<Image> icons;
                     for (const json::Value& path : answer["icons"].toArray())
                         icons.push_back(Image::fromFile(path.toString()));
                     m_card->setIcons(std::move(icons));
                     const json::Value& tiles = answer["tiles"];
                     const char* styles[3] = {"default", "plain", "tinted"};
                     for (int i = 0; i < 3; ++i)
                         m_tiles[i]->setImage(Image::fromFile(tiles[styles[i]].toString()));
                 }
                 if (std::exchange(m_again, false))
                     refresh();
             });
    }

    void changed()
    {
        showSettings();
        refresh();
        showApp();
    }

    // ---------------------------------------------------- one app's own settings

    struct App
    {
        std::string key, name, icon;
        bool added = false;
        Image picture;
    };

    void loadApps()
    {
        send(json::Value::object({{"cmd", "apps"}}), [this](const json::Value& answer) {
            if (failed(answer))
                return;
            m_apps.clear();
            for (const json::Value& app : answer["apps"].toArray())
                m_apps.push_back({app["key"].toString(), app["name"].toString(), app["icon"].toString(),
                                  app["added"].toString("") == "yes",
                                  Image::fromFile(app["picture"].toString())});
            m_globalRow->setImage(Image::fromFile(answer["global"].toString()));
            showList();
        });
    }

    const App* current() const
    {
        for (const App& app : m_apps)
            if (app.added && app.key == m_current)
                return &app;
        return nullptr;
    }

    // Row `slot` of a column, made the first time it is needed.
    AppRow* listRow(Column* column, std::vector<AppRow*>& rows, std::vector<std::string>& keys, size_t slot,
                bool adds)
    {
        if (slot == rows.size()) {
            AppRow* made = column->addChild<AppRow>();
            made->setAddable(adds);
            made->onClicked = [this, &keys, slot, adds] {
                const std::string key = keys[slot];  // the click rearranges the list
                if (adds)
                    keepApp(key, true);
                else
                    select(key);
            };
            rows.push_back(made);
            keys.emplace_back();
        }
        return rows[slot];
    }

    // The list, and either the settings for everything or for the chosen app.
    void showList()
    {
        size_t slot = 0;
        for (const App& app : m_apps) {
            if (!app.added)
                continue;
            AppRow* line = listRow(m_list, m_rows, m_rowKeys, slot, false);
            line->setText(app.name);
            line->setImage(app.picture);
            line->setSelected(app.key == m_current);
            line->setVisible(true);
            m_rowKeys[slot++] = app.key;
        }
        for (; slot < m_rows.size(); ++slot)
            m_rows[slot]->setVisible(false);
        const bool global = !current();
        m_globalRow->setSelected(global);
        m_global->setVisible(global);
        m_card->setVisible(global);
        m_appCard->setVisible(!global);
        m_remove->setEnabled(!global);
        showApp();
    }

    // The adding view takes the place of your apps until one is picked.
    void setAdding(bool adding)
    {
        m_adding = adding;
        m_adder->setVisible(adding);
        m_list->setVisible(!adding);
        if (adding) {
            m_search->setText("");
            showMatches();
        }
    }

    void select(const std::string& key)
    {
        setAdding(false);
        m_current = key;
        m_ownKey.clear();  // wait for this app's settings
        showList();
    }

    // Every installed app not yet in the list whose name holds the search text.
    void showMatches()
    {
        const auto lower = [](std::string value) {
            for (char& c : value)
                c = char(std::tolower(static_cast<unsigned char>(c)));
            return value;
        };
        const std::string text = lower(m_search->text());
        size_t slot = 0;
        for (const App& app : m_apps) {
            if (app.added || lower(app.name).find(text) == std::string::npos)
                continue;
            AppRow* line = listRow(m_adder, m_matches, m_matchKeys, slot, true);
            line->setText(app.name);
            line->setImage(app.picture);
            line->setVisible(true);
            m_matchKeys[slot++] = app.key;
        }
        for (; slot < m_matches.size(); ++slot)
            m_matches[slot]->setVisible(false);
    }

    // Adds or removes an app; removing forgets its settings.
    void keepApp(const std::string& key, bool keep)
    {
        for (App& app : m_apps) {
            if (app.key != key)
                continue;
            app.added = keep;
            json::Value request = json::Value::object(
                {{"cmd", "app"}, {"key", app.key}, {"icon", app.icon}, {"settings", m_settings.toJson()}});
            if (keep)
                request.insert("own", json::Value::object({{"style", ""}}));
            else
                request.insert("remove", "yes");
            send(std::move(request), [this](const json::Value& answer) { failed(answer); });
        }
        select(keep ? key : std::string());
    }

    // Draws the chosen app; with `save`, stores its settings first.
    void showApp(bool save = false)
    {
        const App* chosen = current();
        if (!chosen)
            return;
        const App& app = *chosen;
        json::Value request = json::Value::object(
            {{"cmd", "app"}, {"key", app.key}, {"icon", app.icon}, {"settings", m_settings.toJson()}});
        if (save && m_ownKey == app.key)  // not before its settings have arrived
            request.insert("own", json::Value::object(
                                      {{"style", m_ownStyle}, {"color", m_ownColor}, {"depth", m_ownDepth}}));
        send(std::move(request), [this, key = app.key](const json::Value& answer) {
            if (failed(answer) || key != m_current)
                return;
            const json::Value& own = answer["own"];
            m_ownKey = key;
            m_ownStyle = own["style"].toString("");
            m_ownColor = own["color"].toString("");
            m_ownDepth = own["depth"].toString("");
            m_appStyle->setCurrentIndex(m_ownStyle == "default" ? 1 : m_ownStyle == "plain" ? 2
                                        : m_ownStyle == "tinted" ? 3 : 0);
            m_appDepth->setCurrentIndex(m_ownDepth == "on" ? 1 : m_ownDepth == "off" ? 2 : 0);
            for (size_t i = 0; i < m_appDots.size(); ++i)
                m_appDots[i]->setSelected(m_ownColor == kPresets[i].value);
            m_appTile->setImage(Image::fromFile(answer["picture"].toString()));
        });
    }

    void buildAppCard(AddRemoveButtons* buttons, Column* sidebar, Column* page)
    {
        HeaderButton* add = buttons->add;
        add->setName("app-add");
        m_remove = buttons->remove;
        m_remove->setName("app-remove");

        ScrollView* scroll = sidebar->addChild<ScrollView>();
        scroll->setLayoutHints({.fillWidth = true, .fillHeight = true});
        Column* list = scroll->setContent<Column>();
        list->setSpacing(4);
        list->setMargins({0, 0, 8, 0});  // room for the scroll bar; 10 on each side in all
        m_globalRow = list->addChild<AppRow>();
        m_globalRow->setText("Global (all apps)");
        m_globalRow->onClicked = [this] { select(""); };

        // The search for a new app opens here, above the apps.
        m_adder = list->addChild<Column>();
        m_adder->setSpacing(4);
        m_adder->setLayoutHints({.fillWidth = true});
        m_search = m_adder->addChild<SearchField>("Search apps");
        m_search->setName("app-search");
        m_search->setLayoutHints({.fillWidth = true});
        m_search->onTextEdited = [this] { showMatches(); };
        m_adder->setVisible(false);
        list->addChild<Separator>();
        m_list = list->addChild<Column>();
        m_list->setSpacing(4);
        m_list->setLayoutHints({.fillWidth = true});
        add->onClicked = [this] { setAdding(!m_adding); };
        m_remove->onClicked = [this] { keepApp(m_current, false); };
        m_remove->setEnabled(false);

        m_appCard = page->addChild<Card>();
        Card* card = m_appCard;
        Row* pick = titledRow(card, "Preview of this app");
        m_appTile = pick->addChild<StyleTile>("");

        Row* style = titledRow(card, "Icon style");
        m_appStyle = style->addChild<SegmentedControl>(
            std::vector<std::string>{"Global", "Original", "Dark", "Tinted"});
        m_appStyle->setLayoutHints({.preferredWidth = 320});
        m_appStyle->onCurrentChanged = [this](int index) {
            const char* values[4] = {"", "default", "plain", "tinted"};
            if (index >= 0 && index < 4) {
                m_ownStyle = values[index];
                showApp(true);
            }
        };

        Row* colors = titledRow(card, "Color");
        Button* same = colors->addChild<Button>("Global");
        same->onClicked = [this] {
            m_ownColor = "";
            showApp(true);
        };
        for (const Preset& preset : kPresets) {
            ColorDot* dot = colors->addChild<ColorDot>(Color::rgb(preset.color), preset.name);
            if (m_appDots.empty())
                m_wallpaperDot = dot;
            dot->onClicked = [this, value = preset.value] {
                m_ownColor = value;
                showApp(true);
            };
            m_appDots.push_back(dot);
        }

        Row* depth = titledRow(card, "Depth (dark tinted only)");
        m_appDepth = depth->addChild<SegmentedControl>(std::vector<std::string>{"Global", "On", "Off"});
        m_appDepth->setLayoutHints({.preferredWidth = 230});
        m_appDepth->onCurrentChanged = [this](int index) {
            const char* values[3] = {"", "on", "off"};
            if (index >= 0 && index < 3) {
                m_ownDepth = values[index];
                showApp(true);
            }
        };

        Label* note = card->addChild<Label>("Saved as you choose. Press Apply to update your icons.");
        note->setWrap(true);
        note->setColor(themeText(0.6));
        note->setLayoutHints({.fillWidth = true});
    }

    using Failure = std::function<void(const std::string&)>;

    void work(json::Value request, const std::string& message, Reply done, Failure otherwise = {})
    {
        setBusy(true);
        say(message);
        send(std::move(request),
             [this, done = std::move(done), otherwise = std::move(otherwise)](const json::Value& answer) {
                 if (!failed(answer))
                     return done(answer);
                 if (otherwise)
                     otherwise(answer["error"].toString());
                 finish();
             });
    }

    void finish()
    {
        setBusy(false);
        loadState();
    }

    void setBusy(bool busy)
    {
        m_busy = busy;
        m_apply->setEnabled(!busy);
        m_restore->setEnabled(!busy);
        m_launchpad->setEnabled(m_launchpadAvailable && !busy);
        updateMenu();
    }

    void apply()
    {
        work(json::Value::object({{"cmd", "apply"}, {"settings", m_settings.toJson()}}), "Applying…",
             [this](const json::Value& answer) {
                 std::string text = "Restored your own icons.";
                 std::string details;
                 if (!answer.contains("restored")) {
                     text = "Applied " + std::to_string(answer["apps"].toInt()) + " app icons and "
                         + std::to_string(answer["folders"].toInt()) + " folder icons.";
                     for (const auto& [key, title] : {std::pair{"whole", " Whole-icon tint: "},
                                                      std::pair{"skipped", " Skipped: "}}) {
                         std::string list;
                         for (const json::Value& item : answer[key].toArray())
                             list += (list.empty() ? "" : ", ") + item.toString();
                         if (!list.empty())
                             details += title + list + ".";
                     }
                 }
                 say(text + details);
                 // The icons are done; the Launchpad picture follows them.
                 if (answer["launchpad_installed"].toBool())
                     changeLaunchpad("install", text);
                 else
                     finish();
             });
    }

    void restore()
    {
        work(json::Value::object({{"cmd", "restore"}}), "Restoring…", [this](const json::Value& answer) {
            m_settings.style = "default";
            const std::string text = "Restored your own icons.";
            say(text);
            if (answer["launchpad_installed"].toBool())
                changeLaunchpad("undo", text);
            else
                finish();
        });
    }

    // The switch.
    void launchpad(bool install)
    {
        if (m_busy) {
            showSettings();
            return;
        }
        changeLaunchpad(install ? "install" : "undo", "");
    }

    // Always asks for the password.
    void changeLaunchpad(const char* action, std::string before)
    {
        if (!before.empty())
            before += " ";
        json::Value request = json::Value::object(
            {{"cmd", "launchpad"}, {"action", action}, {"settings", m_settings.toJson()}});
        work(std::move(request), before + "Waiting for your password for the Launchpad button…",
             [this, before](const json::Value& answer) {
                 const bool original = answer["original"].toBool();
                 say(before + "Log out and back in to update the Launchpad button.");
                 popup("Log out to update Launchpad",
                       std::string(original ? "Cutefish's original Launchpad button is back."
                                            : "The Launchpad button has its new look.")
                           + " Log out and back in to see it.");
                 finish();
             },
             [this, before](const std::string& error) {
                 say(before + "Launchpad button not changed: " + error);
                 popup("Launchpad button not changed", error);
             });
    }

    void popup(std::string title, std::string text)
    {
        if (!m_window)
            return;
        m_popup = std::make_unique<ConfirmDialog>(m_window, std::move(title), std::move(text));
        m_popup->setCancelVisible(false);
        m_popup->setConfirmText("OK");
        m_popup->show();
    }

    // ---------------------------------------------------- the colour popup

    // The preview follows the picker; Cancel or closing puts the colour back.
    void pickColor()
    {
        if (!m_window)
            return;
        const std::string before = m_settings.color;
        const std::string& shown = before == "wallpaper" ? m_wallpaperTint : before;
        const uint32_t start = shown.size() == 7 ? uint32_t(std::strtoul(shown.c_str() + 1, nullptr, 16)) : 0x8060E0;

        m_picker = std::make_unique<DialogWindow>(m_window, "Pick a color", 300);
        Column* content = m_picker->setContent<Column>();
        content->setSpacing(14);
        ColorPicker* picker = content->addChild<ColorPicker>(start);
        picker->onPicked = [this](const std::string& color) {
            m_settings.color = color;
            m_custom->setText(color);
            changed();
        };
        Row* buttons = content->addChild<Row>();
        buttons->setSpacing(10);
        buttons->setLayoutHints({.fillWidth = true});
        buttons->addStretch();
        Button* cancel = buttons->addChild<Button>("Cancel");
        Button* done = buttons->addChild<Button>("Done");
        auto keep = std::make_shared<bool>(false);
        cancel->onClicked = [this] { m_picker->close(); };
        done->onClicked = [this, keep] {
            *keep = true;
            m_picker->close();
        };
        m_picker->onClosed = [this, keep, before] {
            if (*keep)
                return;
            m_settings.color = before;
            m_custom->setText(before == "wallpaper" ? "" : before);
            changed();
        };
        m_picker->show();
    }

    // ---------------------------------------------------- the window

    void showSettings()
    {
        const bool tinted = m_settings.style == "tinted";
        const char* styles[3] = {"default", "plain", "tinted"};
        for (int i = 0; i < 3; ++i)
            m_tiles[i]->setSelected(m_settings.style == styles[i]);
        const char* modes[3] = {"light", "dark", "auto"};
        for (int i = 0; i < 3; ++i)
            m_modes[i]->setChecked(m_settings.mode == modes[i]);
        m_modeRow->setVisible(tinted);
        m_lightRow->setVisible(tinted && m_settings.mode != "dark");
        m_lightStyle->setCurrentIndex(m_settings.lightStyle == "pale" ? 1 : 0);

        std::string name = "Custom";
        for (size_t i = 0; i < m_dots.size(); ++i) {
            const bool match = m_settings.color == kPresets[i].value;
            m_dots[i]->setSelected(match);
            if (match)
                name = kPresets[i].name;
        }
        if (m_settings.color == "wallpaper")
            name = "From wallpaper";
        m_colorName->setText(name);
        // Only tinted icons take a colour.
        for (View* row : m_colorRows) {
            row->setEnabled(tinted);
            row->setOpacity(tinted ? 1 : 0.4);
        }

        const bool shaped = m_settings.style != "default";
        m_shape->setEnabled(shaped);
        m_shape->setOpacity(shaped ? 1 : 0.4);
        m_strength->setValue(m_settings.strength);
        m_radius->setValue(m_settings.radius);
        m_padding->setValue(m_settings.padding);
        m_shine->setValue(m_settings.shine);
        m_glint->setChecked(m_settings.glint == "on");
        m_depth->setChecked(m_settings.depth == "on");
        m_depth->setEnabled(m_settings.style == "tinted" && m_settings.mode != "light");
        m_shine->setEnabled(m_settings.glint == "on");
        for (const auto& [field, value] : m_values) {
            field->setText(percent(m_settings.*value));
            if (value == &Settings::shine)
                field->setEnabled(m_settings.glint == "on");
        }
        m_launchpad->setChecked(m_launchpadInstalled);
        updateResets();
        updateMenu();
    }

    // ---------------------------------------------------- the global menu

    void buildMenu(Application& application)
    {
        Menu* own = m_menu.addSubmenu("Icon Tint");
        own->setRole(MenuRole::Application);
        own->addItem("Quit Icon Tint", [&application] { application.quit(); });
        own->setItemKeyEquivalent(0, "q", ControlModifier);

        m_actions = m_menu.addSubmenu("Icons");
        m_actions->addItem("Apply", [this] {
            if (!m_busy)
                apply();
        });
        m_actions->setItemKeyEquivalent(0, "Return", ControlModifier);
        m_actions->addItem("Restore", [this] {
            if (!m_busy)
                restore();
        });

        // Rows 0 to 2 are the styles, 3 is a line, 4 to 6 the modes.
        m_view = m_menu.addSubmenu("Style");
        const char* styles[3] = {"default", "plain", "tinted"};
        const char* styleTitles[3] = {"Default", "Dark", "Tinted"};
        for (int i = 0; i < 3; ++i)
            m_view->addItem(styleTitles[i], [this, value = styles[i]] {
                m_settings.style = value;
                changed();
            });
        m_view->addSeparator();
        const char* modes[3] = {"light", "dark", "auto"};
        const char* modeTitles[3] = {"Light Mode", "Dark Mode", "Automatic"};
        for (int i = 0; i < 3; ++i)
            m_view->addItem(modeTitles[i], [this, value = modes[i]] {
                m_settings.mode = value;
                changed();
            });
    }

    void updateMenu()
    {
        if (!m_view)
            return;
        m_actions->setItemEnabled(0, !m_busy);
        m_actions->setItemEnabled(1, !m_busy);
        const char* styles[3] = {"default", "plain", "tinted"};
        const char* modes[3] = {"light", "dark", "auto"};
        for (int i = 0; i < 3; ++i) {
            m_view->setItemChecked(i, m_settings.style == styles[i]);
            m_view->setItemChecked(4 + i, m_settings.mode == modes[i]);
            m_view->setItemEnabled(4 + i, m_settings.style == "tinted");
        }
    }

    static Label* heading(Column* column, const char* text)
    {
        Label* label = column->addChild<Label>(text);
        label->setWeight(700);
        return label;
    }

    // A row with its title on the left; controls added after it sit on the right.
    static Row* titledRow(View* parent, const char* title)
    {
        Row* row = parent->addChild<Row>();
        row->setSpacing(8);
        row->setLayoutHints({.fillWidth = true});
        row->addChild<Label>(title);
        row->addStretch();
        return row;
    }

    // A reset button at the end of a row; it shows as dimmed at the default.
    void addReset(View* row, const char* what, std::function<bool()> differs, std::function<void()> reset)
    {
        ResetButton* button = row->addChild<ResetButton>(what);
        button->setName(std::string("reset:") + what);
        button->onClicked = [this, reset = std::move(reset)] {
            reset();
            changed();
        };
        m_resets.emplace_back(button, std::move(differs));
    }

    void updateResets()
    {
        for (const auto& [button, differs] : m_resets)
            button->setChanged(differs());
    }

    static std::string percent(double value)
    {
        char text[16];
        std::snprintf(text, sizeof(text), "%g", std::round(value * 1000) / 10);
        return text;
    }

    Slider* slider(View* parent, const char* title, const char* name, double to, double Settings::* value)
    {
        Row* row = titledRow(parent, title);
        TextField* field = row->addChild<TextField>();
        field->setName(std::string("value:") + name);
        field->setMaximumLength(5);
        field->setHorizontallyCentered(true);
        field->setLayoutHints({.preferredWidth = 62});
        Slider* slider = row->addChild<Slider>();
        field->onEditingFinished = [this, value, field, to] {
            std::string text = field->text();
            std::replace(text.begin(), text.end(), ',', '.');
            char* end = nullptr;
            const double typed = std::strtod(text.c_str(), &end);
            // Anything that is not a number, or is unchanged, leaves the value alone.
            if (end != text.c_str() && std::isfinite(typed) && field->text() != percent(m_settings.*value)) {
                m_settings.*value = std::clamp(typed / 100, 0.0, to);
                changed();
            }
            field->setText(percent(m_settings.*value));
        };
        m_values.emplace_back(field, value);
        slider->setName(name);
        slider->setRange(0, to);
        slider->setStepSize(to / 80);
        slider->setLayoutHints({.preferredWidth = 270});
        // The value as a percentage, to read or to type.
        slider->onMoved = [this, value, field](double moved) {
            m_settings.*value = moved;
            field->setText(percent(moved));
            updateResets();
            refresh();
        };
        addReset(
            row, name, [this, value] { return std::abs(m_settings.*value - Settings{}.*value) > 0.001; },
            [this, value] { m_settings.*value = Settings{}.*value; });
        return slider;
    }

    void build()
    {
        auto shell = std::make_unique<Shell>();
        Column* sidebar = shell->sidebar();
        sidebar->setMargins({10, FrostedPage::kHeader + 6, 2, 10});  // the list adds 8 on the right
        sidebar->setSpacing(8);
        Column* root = shell->content();
        FrostedPage* frosted = root->addChild<FrostedPage>();
        WindowHeader* header = shell->header();
        header->setContentUnderButtons(true);
        HeaderBar* bar_top = header->setContent<HeaderBar>(Shell::kSidebar);

        Column* page = frosted->scroll()->setContent<Column>();
        page->setMargins({20, FrostedPage::kHeader + 6, 20, 18});
        page->setSpacing(10);

        m_card = page->addChild<PreviewCard>();

        buildAppCard(bar_top->buttons, sidebar, page);
        m_global = page->addChild<Column>();
        m_global->setSpacing(10);
        m_global->setLayoutHints({.fillWidth = true});

        heading(m_global, "Theme");
        Card* theme = m_global->addChild<Card>();
        Row* styles = titledRow(theme, "Icon style");
        const char* titles[3] = {"Default", "Dark", "Tinted"};
        const char* values[3] = {"default", "plain", "tinted"};
        for (int i = 0; i < 3; ++i) {
            m_tiles[i] = styles->addChild<StyleTile>(titles[i]);
            m_tiles[i]->setName(std::string("style:") + values[i]);
            m_tiles[i]->onClicked = [this, value = values[i]] {
                m_settings.style = value;
                changed();
            };
        }

        addReset(
            styles, "icon style", [this] { return m_settings.style != Settings{}.style; },
            [this] { m_settings.style = Settings{}.style; });

        m_modeRow = theme->addChild<Row>();
        m_modeRow->setSpacing(12);
        m_modeRow->setLayoutHints({.fillWidth = true});
        m_modeRow->addStretch();
        const char* modeTitles[3] = {"Light", "Dark", "Auto"};
        const char* modeValues[3] = {"light", "dark", "auto"};
        for (int i = 0; i < 3; ++i) {
            m_modes[i] = m_modeRow->addChild<RadioButton>(modeTitles[i]);
            m_modes[i]->setName(std::string("mode:") + modeValues[i]);
            m_modes[i]->setGroup(&m_modeGroup);
        }
        m_modeGroup.onChanged = [this](int index) {
            const char* values[3] = {"light", "dark", "auto"};
            if (index >= 0 && index < 3) {
                m_settings.mode = values[index];
                changed();
            }
        };

        addReset(
            m_modeRow, "light or dark", [this] { return m_settings.mode != Settings{}.mode; },
            [this] { m_settings.mode = Settings{}.mode; });

        m_lightRow = titledRow(theme, "Light mode style");
        m_lightStyle = m_lightRow->addChild<SegmentedControl>(std::vector<std::string>{"Colored tile", "Pale tile"});
        m_lightStyle->setName("light-style");
        m_lightStyle->setLayoutHints({.preferredWidth = 230});
        m_lightStyle->onCurrentChanged = [this](int index) {
            m_settings.lightStyle = index ? "pale" : "colour";
            changed();
        };

        addReset(
            m_lightRow, "light mode style", [this] { return m_settings.lightStyle != Settings{}.lightStyle; },
            [this] { m_settings.lightStyle = Settings{}.lightStyle; });

        theme->addChild<Separator>();
        Row* colorTitle = titledRow(theme, "Icon & folder color");
        m_colorName = colorTitle->addChild<Label>();
        m_colorName->setColor(themeText(0.6));
        m_colorName->setElide(Label::Elide::Middle);
        m_colorName->setLayoutHints({.maximumWidth = 300});

        Row* dots = theme->addChild<Row>();
        dots->setSpacing(6);
        dots->setLayoutHints({.fillWidth = true});
        dots->addStretch();
        for (const Preset& preset : kPresets) {
            ColorDot* dot = dots->addChild<ColorDot>(Color::rgb(preset.color), preset.name);
            dot->setName(std::string("color:") + preset.name);
            dot->onClicked = [this, value = preset.value] {
                m_settings.color = value;
                m_custom->setText("");
                changed();
            };
            m_dots.push_back(dot);
        }

        Row* custom = titledRow(theme, "Custom color");
        m_custom = custom->addChild<TextField>();
        m_custom->setName("custom");
        m_custom->setPlaceholder("#rrggbb");
        m_custom->setMaximumLength(7);
        m_custom->setLayoutHints({.preferredWidth = 110});
        m_custom->onTextEdited = [this] {
            std::string text = m_custom->text();
            if (!text.empty() && text[0] != '#')
                text.insert(0, 1, '#');
            if (text.size() == 7 && text.find_first_not_of("0123456789abcdefABCDEF", 1) == std::string::npos) {
                m_settings.color = text;
                changed();
            }
        };
        Button* pick = custom->addChild<Button>("Pick\u2026");
        pick->setName("pick");
        pick->onClicked = [this] { pickColor(); };
        addReset(
            custom, "color", [this] { return m_settings.color != Settings{}.color; },
            [this] {
                m_settings.color = Settings{}.color;
                m_custom->setText("");
            });

        m_colorRows = {colorTitle, dots, custom};

        heading(m_global, "Shape");
        m_shape = m_global->addChild<Card>();
        m_strength = slider(m_shape, "Tint strength", "strength", 1, &Settings::strength);
        m_radius = slider(m_shape, "Corner radius", "radius", 0.5, &Settings::radius);
        m_padding = slider(m_shape, "Padding", "padding", 0.2, &Settings::padding);
        m_shape->addChild<Separator>();
        Row* depth = titledRow(m_shape, "Depth (layered shades)");
        m_depth = depth->addChild<Switch>();
        m_depth->setName("depth");
        m_depth->onToggled = [this](bool on) {
            m_settings.depth = on ? "on" : "off";
            changed();
        };
        addReset(
            depth, "depth",
            [this] {  // greyed out together with its switch
                return m_settings.style == "tinted" && m_settings.mode != "light"
                    && m_settings.depth != Settings{}.depth;
            },
            [this] { m_settings.depth = Settings{}.depth; });
        Row* glint = titledRow(m_shape, "Highlight on the tile edges");
        m_glint = glint->addChild<Switch>();
        m_glint->setName("glint");
        m_glint->onToggled = [this](bool on) {
            m_settings.glint = on ? "on" : "off";
            changed();
        };
        addReset(
            glint, "highlight", [this] { return m_settings.glint != Settings{}.glint; },
            [this] { m_settings.glint = Settings{}.glint; });
        m_shine = slider(m_shape, "Highlight strength", "highlight-strength", 1, &Settings::shine);

        heading(m_global, "Optional");  // global only: hidden while an app is picked
        Card* optional = m_global->addChild<Card>();
        Row* button = titledRow(optional, "Match the Launchpad button");
        m_launchpad = button->addChild<Switch>();
        m_launchpad->setName("launchpad");
        m_launchpad->onToggled = [this](bool on) { launchpad(on); };
        Label* note = optional->addChild<Label>(
            "This changes a Cutefish system file, so it asks for your password, also each time you then "
            "press Apply or Restore. The original is kept. Log out and back in to see the change.");
        note->setWrap(true);
        note->setColor(themeText(0.6));
        note->setFontSize(Theme::current().smallFontSize() + 1);
        note->setLayoutHints({.fillWidth = true});

        Row* bar = root->addChild<Row>();
        bar->setMargins({20, 10, 20, 14});
        bar->setSpacing(10);
        bar->setLayoutHints({.fillWidth = true});
        m_status = bar->addChild<Label>("Loading…");
        m_status->setWrap(true);
        m_status->setMaximumLineCount(2);
        m_status->setElide(Label::Elide::Right);
        m_status->setColor(themeText(0.6));
        m_status->setLayoutHints({.fillWidth = true});
        m_restore = bar->addChild<Button>("Restore");
        m_restore->setName("restore");
        m_restore->onClicked = [this] { restore(); };
        m_apply = bar->addChild<Button>("Apply");
        m_apply->setName("apply");
        m_apply->onClicked = [this] { apply(); };

        m_root = std::move(shell);
        showSettings();
    }

    Menu m_menu;
    Menu* m_actions = nullptr;
    Menu* m_view = nullptr;
    cutefish::base::Process m_helper;
    cutefish::base::Timer m_reload;
    cutefish::base::dbus::Match m_wallpaperMatch;
    std::string m_directory;
    std::string m_buffer;
    std::string m_wallpaperTint;
    std::unique_ptr<DialogWindow> m_picker;
    std::unique_ptr<DialogWindow> m_packDialog;
    bool m_packWarned = false;
    std::map<int, Reply> m_replies;
    int m_requests = 0;
    bool m_loaded = false, m_previewing = false, m_again = false, m_busy = false;
    bool m_launchpadInstalled = false, m_launchpadAvailable = false;
    Window* m_window = nullptr;
    std::unique_ptr<ConfirmDialog> m_popup;
    Settings m_settings;
    ButtonGroup m_modeGroup;
    std::unique_ptr<View> m_root;
    PreviewCard* m_card = nullptr;
    StyleTile* m_tiles[3] = {};
    RadioButton* m_modes[3] = {};
    Row* m_modeRow = nullptr;
    Row* m_lightRow = nullptr;
    SegmentedControl* m_lightStyle = nullptr;
    std::vector<ColorDot*> m_dots;
    std::vector<std::pair<TextField*, double Settings::*>> m_values;
    std::vector<std::pair<ResetButton*, std::function<bool()>>> m_resets;
    std::vector<View*> m_colorRows;
    Label* m_colorName = nullptr;
    Label* m_status = nullptr;
    TextField* m_custom = nullptr;
    Card* m_shape = nullptr;
    Slider* m_strength = nullptr;
    Slider* m_radius = nullptr;
    Slider* m_padding = nullptr;
    Slider* m_shine = nullptr;
    Switch* m_glint = nullptr;
    Switch* m_depth = nullptr;
    Switch* m_launchpad = nullptr;
    std::vector<App> m_apps;
    std::string m_current;  // empty: the global settings
    std::string m_ownKey, m_ownStyle, m_ownColor, m_ownDepth;
    std::vector<std::string> m_rowKeys, m_matchKeys;
    AppRow* m_globalRow = nullptr;
    std::vector<AppRow*> m_rows, m_matches;
    Column* m_list = nullptr;
    bool m_adding = false;
    Column* m_global = nullptr;
    Column* m_adder = nullptr;
    Card* m_appCard = nullptr;
    HeaderButton* m_remove = nullptr;
    TextField* m_search = nullptr;
    StyleTile* m_appTile = nullptr;
    SegmentedControl* m_appStyle = nullptr;
    SegmentedControl* m_appDepth = nullptr;
    std::vector<ColorDot*> m_appDots;
    ColorDot* m_wallpaperDot = nullptr;
    Button* m_apply = nullptr;
    Button* m_restore = nullptr;
};

std::string ownDirectory()
{
    char path[4096];
    const ssize_t length = readlink("/proc/self/exe", path, sizeof(path) - 1);
    if (length <= 0)
        return ".";
    const std::string file(path, size_t(length));
    return file.substr(0, file.rfind('/'));
}

} // namespace

#ifndef CUTEFISH_TINT_NO_MAIN
int main(int argc, char** argv)
{
    Application application(argc, argv);
    application.setApplicationId("cutefish-tint");

    Window window;
    window.setTitle("Icon Tint");
    window.setMinimumSize({860, 480});
    window.resize({900, 760});
    window.addShortcut(ControlModifier, key::letter('q'), [&application] { application.quit(); });

    AppearanceApp app(application, ownDirectory());
    std::unique_ptr<View> root = app.takeRoot();
    Shell* shell = static_cast<Shell*>(root.get());
    const auto repaint = [&window, shell] {
        shell->updateBackground();
        window.requestLayout();
        shell->requestPaint();
    };
    window.onActiveChanged = repaint;
    window.onStatesChanged = repaint;
    window.setContentView(std::move(root));
    app.setWindow(&window);
    application.setMainMenu(app.menu());
    window.addShortcut(ControlModifier, key::Return, [&app] { app.applyFromKeyboard(); });
    window.show();
    app.start();
    const int status = application.run();
    application.setMainMenu(nullptr);
    return status;
}
#endif
