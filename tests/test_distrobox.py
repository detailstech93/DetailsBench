"""Read-only Linux (Bazzite, Silverblue: rpm-ostree): test packages go into the app's distrobox (owner 2026-12-11)."""
from app.frames.linux_install import distro_family
from app.install import distrobox, plans


def which(name):
    return {"distrobox": "/usr/bin/distrobox", "pkexec": "/usr/bin/pkexec", "dnf": "/usr/bin/dnf"}.get(name)


def test_commands_make_the_box_once_install_and_export(monkeypatch):
    out, why = distrobox.commands(["glmark2"], which, exists=lambda: False, os_release={"VERSION_ID": "44"})
    assert why is None
    assert out[0] == ["/usr/bin/distrobox", "create", "--yes", "--name", "detailsbench", "--image",
                      "registry.fedoraproject.org/fedora-toolbox:44"]
    assert out[1][-8:] == ["dnf", "install", "-y", "glmark2", *distrobox.GRAPHICS] and "sudo" in out[1]
    assert "mesa-libEGL" in distrobox.GRAPHICS and "mesa-libEGL" not in out[2]    # the box's own, never exported
    assert out[2][:6] == ["/usr/bin/distrobox", "enter", "detailsbench", "--", "sh", "-c"]
    assert out[2][-1] == "glmark2" and "distrobox-export --bin" in out[2][6]
    again, _ = distrobox.commands(["fio"], which, exists=lambda: True, os_release={"VERSION_ID": "44"})
    assert len(again) == 2 and not any("create" in c for c in again)
    assert distrobox.commands(["fio"], lambda n: None)[1].startswith("this is a read-only system")


def test_fedora_installs_go_to_the_box_only_on_a_read_only_system(monkeypatch):
    monkeypatch.setattr(distrobox, "immutable", lambda: True)
    monkeypatch.setattr(distrobox, "box_exists", lambda *a, **k: True)
    out, why = plans.linux_commands("fedora", "vkmark", which)
    assert why is None and all("distrobox" in c[0] for c in out) and not any("pkexec" in c[0] for c in out)
    monkeypatch.setattr(distrobox, "immutable", lambda: False)
    out, _ = plans.linux_commands("fedora", "vkmark", which)
    assert out[0][0] == "/usr/bin/pkexec" and "dnf" in out[0][1]


def test_bazzite_is_fedora_and_libraries_come_first(tmp_path):
    assert distro_family({"ID": "bazzite", "ID_LIKE": "fedora"}) == "fedora"
    assert distro_family({"ID": "bazzite"}) == "fedora"
    assert distrobox.library_path_with_ours("/x", tmp_path / "none") == "/x"
    import os
    assert distrobox.library_path_with_ours("/x", tmp_path) == os.pathsep.join([str(tmp_path), "/x"])
    assert distrobox.image({"VERSION_ID": "rawhide"}).endswith(":latest")


def test_question_says_distrobox_not_password():
    from app.ui.install_flow import linux_question
    text = linux_question("glmark2", {"package": "glmark2", "family": "fedora"},
                          [["/usr/bin/distrobox", "enter", "detailsbench", "--", "sudo", "dnf", "install", "-y", "glmark2"]])
    assert "distrobox" in text and "no password" in text and "dnf install" not in text
