"""
Central location for all constants used throughout MakeProject.
Provides easy customization and better maintainability.
"""

# ============================================================================
# Colors
# ============================================================================

class Colors:
    """Color constants used throughout the application."""

    # Primary colors
    PRIMARY_GREEN = "#247b70"
    ACCENT_TEAL = "#85bcb1"

    # Status colors
    ERROR_RED = "#E74C3C"
    WARNING_ORANGE = "#F39C12"
    SUCCESS_GREEN = PRIMARY_GREEN

    # UI element colors (dark theme)
    DARK_COMMENT = "#a1a4ad"
    DARK_BACKGROUND = "#202124"
    DARK_FOREGROUND = "#e1e2e5"

    # UI element colors (light theme)
    LIGHT_COMMENT = "#686b73"
    LIGHT_BACKGROUND = "#FFFFFF"
    LIGHT_FOREGROUND = "#292b30"

    # Toggle switch colors
    TOGGLE_ON = PRIMARY_GREEN
    TOGGLE_OFF = "#9E9E9E"
    TOGGLE_THUMB = "#FFFFFF"

    # Code highlighting colors (dark theme)
    DARK_KEYWORD = "#c5a5d6"
    DARK_STRING = "#d4bd8b"
    DARK_NUMBER = "#d5a799"
    DARK_BUILTIN = "#c5a5d6"

    # Gutter colors
    GUTTER_DARK_BG = "#202124"
    GUTTER_DARK_FG = "#a1a4ad"
    GUTTER_LIGHT_BG = "#ffffff"
    GUTTER_LIGHT_FG = "#686b73"

    # Current line highlight
    CURRENT_LINE_DARK = "#292b30"
    CURRENT_LINE_LIGHT = "#f4f6f5"


# ============================================================================
# Font Settings
# ============================================================================

class FontSizes:
    """Font size constants and validation ranges."""

    # Default sizes
    DEFAULT_UI = 12
    DEFAULT_EDITOR = 12

    # Valid range
    MIN = 8
    MAX = 36

    # Relative size adjustments
    HEADER_OFFSET = 0      # Headers share the normal UI size
    BUTTON_OFFSET = 0
    BADGE_OFFSET = -2      # Badges are -2pt


class FontFamilies:
    """Font family fallback chains."""

    # Code/monospace fonts
    CODE_FONTS = [
        "SF Mono",
        "Menlo",
        "Fira Code",
        "JetBrains Mono",
        "Consolas",
        "Courier New",
        "monospace"
    ]

    # UI fonts
    UI_FONTS = [
        ".AppleSystemUIFont",
        "SF Pro Text",
        "Helvetica Neue",
        "Segoe UI",
        "Fira Sans",
        "Arial",
        "sans-serif"
    ]


# ============================================================================
# UI Widget Dimensions
# ============================================================================

class Dimensions:
    """Size constants for UI widgets."""

    # Toggle switch
    TOGGLE_WIDTH = 44
    TOGGLE_HEIGHT = 24
    TOGGLE_THUMB_RADIUS = 8
    TOGGLE_THUMB_MARGIN = 4

    # List items
    LIST_ITEM_HEIGHT = 28
    LIST_ITEM_BASE_INDENT = 2       # Compact inset; hierarchy is carried by tree guides
    LIST_ITEM_INDENT = 25           # Left margin for nested items (templates in folders)

    # Margins and spacing
    PANEL_MARGIN = 12
    PANEL_SPACING = 8
    WIDGET_SPACING = 4

    # Splitter sizes
    DEFAULT_LEFT_PANEL = 180
    DEFAULT_RIGHT_PANEL = 400


# ============================================================================
# Timing
# ============================================================================

class Timing:
    """Timing constants for animations and debouncing."""

    # Animations
    TOGGLE_ANIMATION_MS = 150
    FADE_ANIMATION_MS = 200
    FOLDER_EXPAND_ANIMATION_MS = 150

    # Debouncing
    REFRESH_DEBOUNCE_MS = 100
    PREVIEW_DEBOUNCE_MS = 250
    CLICK_DEBOUNCE_MS = 250
    FOLDER_CLICK_DEBOUNCE_MS = 0  # Apply on the next event-loop turn; no artificial click delay
    FOLDER_RENAME_DOUBLE_CLICK_MS = 250  # Deliberate rename; slower repeat clicks toggle
    HISTORY_COMMIT_MS = 400

    # Delays
    UPDATE_CHECK_DELAY_MS = 2000
    FOCUS_DELAY_MS = 50
    RESTORE_DELAY_MS = 0


# ============================================================================
# Cache Limits
# ============================================================================

class CacheLimits:
    """Maximum sizes for various caches."""

    PREFERENCES_CACHE = 1           # Single preferences dict
    TEMPLATE_LIST_CACHE = 1         # Single list
    TEMPLATE_CONTENT_CACHE = 50     # LRU cache for template content
    YAML_PARSE_CACHE = 10           # Recent YAML parse results
    WIDGET_POOL_SIZE = 20           # Maximum pooled widgets per type


# ============================================================================
# File System
# ============================================================================

class FileSystem:
    """File system related constants."""

    # Ignored directories
    IGNORED_VCS_DIRS = {".git", ".hg", ".svn"}

    # Ignored files
    IGNORED_OS_FILES = {
        ".DS_Store",
        ".localized",
        "Thumbs.db",
        "desktop.ini"
    }

    # File extensions
    YAML_EXTENSION = ".yaml"
    PYTHON_EXTENSION = ".py"


# ============================================================================
# Validation
# ============================================================================

class Validation:
    """Validation constants and patterns."""

    # Font size validation
    FONT_SIZE_RANGE = (FontSizes.MIN, FontSizes.MAX)

    # Template name restrictions
    MAX_TEMPLATE_NAME_LENGTH = 255

    # Reserved template names (if needed in future)
    RESERVED_NAMES = set()


# ============================================================================
# Default Content
# ============================================================================

class Defaults:
    """Default content for various features."""

    # Default custom token
    DEFAULT_CUSTOM_TOKEN_NAME = "email"
    DEFAULT_CUSTOM_TOKEN_VALUE = "myemail@gmail.com"

    # Default template content
    UNTITLED_PROJECT_NAME = "untitled project"

    # Placeholder texts
    TEMPLATE_NAME_PLACEHOLDER = "Template name..."
    FOLDER_NAME_PLACEHOLDER = "Folder name..."
    NEW_FOLDER_PREFIX = "New Folder"


# ============================================================================
# Application Info
# ============================================================================

class App:
    """Application-level constants."""

    NAME = "MakeProject"
    COAUTHOR = "Claude Sonnet 4.5 <noreply@anthropic.com>"
