"""About page (plan 4.3): the channel's text and links, the version, how we test."""
import pytest

pytest.importorskip("PySide6")


def test_about_page_opens_the_channel_and_says_how_we_test():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app import __version__
    from app.ui.about_page import AboutPage, GITHUB, HOW_WE_TEST, YOUTUBE
    opened = []
    page = AboutPage(open_link=opened.append)
    page.youtube_btn.click()
    page.github_btn.click()
    assert opened == [YOUTUBE, GITHUB]
    assert YOUTUBE == "https://www.youtube.com/@Detailstech93"
    asked = []
    page.problem_requested.connect(lambda: asked.append(1))
    page.problem_btn.click()
    assert asked == [1]
    from PySide6.QtWidgets import QLabel
    texts = " ".join(label.text() for label in page.findChildren(QLabel))
    assert f"Version {__version__}-beta" in texts
    assert "An Arabic tech lab: we actually test, and we tell the truth." in texts
    assert len(HOW_WE_TEST) == 7 and "Every result gets a trust word." in texts
