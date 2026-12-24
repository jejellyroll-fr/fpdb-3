"""styles.py

Fournit les feuilles de style (QSS) dynamiques et les palettes de couleurs
synchronisées avec le ThemeManager de FPDB.
"""

from __future__ import annotations

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.ThemeManager import ThemeManager


def get_theme_palette() -> dict[str, str]:
    """Récupère la palette de couleurs normalisée du thème actif."""
    return ThemeManager().get_legacy_palette()


def get_modern_qss() -> str:
    """Génère la feuille de style QSS globale pour les composants modernes."""
    c = get_theme_palette()

    # Text colors
    text_color = c.get("text", "#edf2f7")
    muted_color = c.get("muted_text", "#a0aec0")

    # Border & backgrounds
    border_color = c.get("border", "#4a5568")
    bg_window = c.get("window", "#2d3748")
    bg_card = c.get("sidebar", "#1a202c")
    bg_base = c.get("base", "#1a202c")

    # Accents
    accent = c.get("accent", "#319795")
    accent_hover = c.get("accent_hover", "#4fd1c5")
    # The accent made to read on the window, as a label and as a line: raw, it was
    # 1.93:1 on light_blue (#1151).
    accent_text = c.get("accent_text", accent)
    accent_indicator = c.get("accent_indicator", accent)
    # A pair made to read. White on the accent, 1.23:1 on dark_teal, was only hidden by the
    # application's own rule for the selected rows (#1151).
    selection = c.get("selection", accent)
    selection_text = c.get("highlighted_text", "#101820")
    # The accent of a pressed button is another ground than the selection's.
    pressed_text = color_contrast.text_on(accent_hover)

    # Up/Down (Profit/Loss colors)
    color_up = c.get("graph_up", "#48bb78")
    color_down = c.get("graph_down", "#f56565")

    # Détection dynamique du mode sombre/clair
    dark = True
    try:
        h = bg_window.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        yiq = ((r * 299) + (g * 587) + (b * 114)) / 1000
        dark = yiq < 128
    except (AttributeError, ValueError):
        dark = True

    # Variables translucides pour adapter automatiquement aux fonds
    border_rgba = "rgba(255, 255, 255, 0.08)" if dark else "rgba(0, 0, 0, 0.08)"
    grid_rgba = "rgba(255, 255, 255, 0.06)" if dark else "rgba(0, 0, 0, 0.06)"
    alt_bg_rgba = "rgba(255, 255, 255, 0.02)" if dark else "rgba(0, 0, 0, 0.02)"
    card_border_rgba = "rgba(255, 255, 255, 0.12)" if dark else "rgba(0, 0, 0, 0.12)"

    return f"""
    /* Style général des onglets - Flat / Web moderne */
    QTabWidget::panel {{
        border: 1px solid {border_rgba};
        background-color: {bg_window};
        border-radius: 8px;
    }}
    QTabBar::tab {{
        background-color: transparent;
        color: {muted_color};
        border: none;
        padding: 10px 20px;
        margin-right: 4px;
        font-weight: bold;
        font-size: 12px;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }}
    QTabBar::tab:selected {{
        color: {accent_text};
        border-bottom: 2px solid {accent_indicator};
    }}
    QTabBar::tab:hover:!selected {{
        color: {text_color};
        border-bottom: 2px solid {border_rgba};
    }}

    /* Cartes KPI du Tableau de bord */
    QFrame#kpiCard {{
        background-color: {bg_card};
        border: 1px solid {card_border_rgba};
        border-radius: 8px;
    }}
    QLabel#kpiTitle {{
        color: {muted_color};
        font-size: 11px;
        font-weight: bold;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }}
    QLabel#kpiValue {{
        color: {text_color};
        font-size: 22px;
        font-weight: bold;
    }}
    QLabel#kpiValueGreen {{
        color: {color_up};
        font-size: 22px;
        font-weight: bold;
    }}
    QLabel#kpiValueRed {{
        color: {color_down};
        font-size: 22px;
        font-weight: bold;
    }}

    /* Tableaux de statistiques modernisés (sans grille verticale) */
    QTableView {{
        background-color: {bg_base};
        gridline-color: transparent; /* Masquer la grille système par défaut */
        selection-background-color: {selection};
        selection-color: {selection_text};
        border: 1px solid {border_rgba};
        border-radius: 8px;
        font-size: 12px;
        alternate-background-color: {alt_bg_rgba};
    }}
    QTableView::item {{
        padding: 8px 12px;
        border: none;
        border-bottom: 1px solid {grid_rgba}; /* Ligne horizontale uniquement */
    }}
    QTableView::item:selected {{
        background-color: {selection};
        color: {selection_text};
        selection-color: {selection_text}; /* the ink Qt paints, which `color` alone does not set */
    }}
    QHeaderView::section {{
        background-color: {bg_card};
        color: {muted_color};
        padding: 10px 12px;
        border: none;
        border-bottom: 2px solid {accent}; /* Soulignement de l'en-tête */
        font-weight: bold;
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }}
    QHeaderView::section:hover {{
        background-color: {selection};
        color: {selection_text};
    }}

    /* Scrollbars */
    QScrollBar:vertical {{
        background-color: {bg_base};
        width: 8px;
        margin: 0px;
    }}
    QScrollBar::handle:vertical {{
        background-color: {border_color};
        min-height: 20px;
        border-radius: 4px;
    }}
    QScrollBar::handle:vertical:hover {{
        background-color: {accent};
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        border: none;
        background: none;
        height: 0px;
    }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: none;
    }}

    QScrollBar:horizontal {{
        background-color: {bg_base};
        height: 8px;
        margin: 0px;
    }}
    QScrollBar::handle:horizontal {{
        background-color: {border_color};
        min-width: 20px;
        border-radius: 4px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background-color: {accent};
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        border: none;
        background: none;
        width: 0px;
    }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
        background: none;
    }}

    /* QGroupBox, QComboBox, QSpinBox */
    QGroupBox {{
        border: 1px solid {border_rgba};
        border-radius: 8px;
        margin-top: 6px;
        padding-top: 10px;
        background-color: {bg_card};
    }}
    QComboBox, QSpinBox {{
        background-color: {bg_base};
        border: 1px solid {border_rgba};
        border-radius: 5px;
        padding: 4px 8px;
        color: {text_color};
        min-height: 24px;
    }}
    QComboBox:hover, QSpinBox:hover {{
        border-color: {accent};
    }}

    /* Splitters */
    QSplitter::handle {{
        background-color: {border_rgba};
    }}
    QSplitter::handle:horizontal {{
        width: 1px;
    }}
    QSplitter::handle:vertical {{
        height: 1px;
    }}

    /* Boutons et éléments interactifs */
    QPushButton {{
        background-color: {bg_card};
        border: 1px solid {border_rgba};
        border-radius: 5px;
        color: {text_color};
        padding: 6px 12px;
        font-weight: bold;
    }}
    QPushButton:hover {{
        background-color: {selection};
        border-color: {accent_hover};
        color: {selection_text};
    }}
    QPushButton:pressed {{
        background-color: {accent_hover};
        color: {pressed_text};
    }}

    /* Grille de Starting Hands */
    QFrame#handCell {{
        border: 1px solid {grid_rgba};
        border-radius: 2px;
    }}
    QLabel#handCellText {{
        font-size: 10px;
        font-weight: bold;
        color: {text_color};
    }}
    """
