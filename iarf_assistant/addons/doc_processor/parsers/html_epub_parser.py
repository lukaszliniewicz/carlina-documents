from __future__ import annotations

import hashlib
import os
import posixpath
import re
import stat
import tempfile
import zipfile
from html import escape
from pathlib import Path
from urllib.parse import unquote, unquote_to_bytes, urlparse
from xml.etree.ElementTree import ParseError

from bs4 import BeautifulSoup

from carlina.core.semantic_html import SAFE_TOKEN_RE, split_url
from iarf_assistant.core.upload_paths import uploads_root

from ..archive_safety import (
    MAX_ARCHIVE_HTML_BYTES,
    ArchiveSafetyError,
    parse_safe_xml,
    read_zip_member,
    validate_zip_archive,
)
from ..note_marks import MISSING_TARGET, name_anchors, prepare_imported_references
from ..reference_repair import ReferenceRepair, readable_excerpt
from .import_content import (
    StoreImage,
    decode_source,
    guessed_encoding,
    prepare_content,
    settle_images,
)
from .mathml import local_name, math_to_tex

MAX_DOCX_IMAGE_BYTES = 25 * 1024 * 1024
_MALFORMED_ESCAPE_RE = re.compile(r"%(?![0-9a-fA-F]{2})")
_UNSAFE_ENCODED_PATH_CHARACTER_RE = re.compile(r"%(?:2f|5c|3f|23|25|3a)", re.IGNORECASE)


def _docx_image_member(source: str, archive_members: set[str]) -> str | None:
    """Return one exact package-local image member, without resolving paths."""
    parsed = split_url(source)
    if parsed is None:
        return None
    if (
        parsed.scheme
        or parsed.netloc
        or "?" in source
        or "#" in source
        or not parsed.path
        or parsed.path.startswith("/")
        or "\\" in parsed.path
        or _MALFORMED_ESCAPE_RE.search(parsed.path)
        or _UNSAFE_ENCODED_PATH_CHARACTER_RE.search(parsed.path)
    ):
        return None
    try:
        decoded_path = unquote_to_bytes(parsed.path).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    components = decoded_path.split("/")
    if (
        decoded_path.startswith("/")
        or "\\" in decoded_path
        or any(component in {"", ".", ".."} for component in components)
    ):
        return None
    member = f"word/{decoded_path}"
    if member not in archive_members:
        raise ArchiveSafetyError("DOCX references an image missing from its package.")
    return member


def _docx_image_filename(member: str, data: bytes, prefix: str = "docx") -> str:
    suffix = Path(member).suffix.removeprefix(".")
    if not suffix or not re.fullmatch(r"[A-Za-z0-9]{1,10}", suffix):
        suffix = "bin"
    return f"{prefix}_{hashlib.sha256(data).hexdigest()}.{suffix.lower()}"


def _existing_docx_image_matches(output_path: Path, data: bytes) -> bool:
    try:
        existing_stat = output_path.lstat()
    except FileNotFoundError:
        return False
    if (
        not stat.S_ISREG(existing_stat.st_mode)
        or stat.S_ISLNK(existing_stat.st_mode)
        or existing_stat.st_nlink != 1
    ):
        raise ArchiveSafetyError("DOCX image output is not an unlinked regular file.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(output_path, flags)
    except OSError as exc:
        raise ArchiveSafetyError("DOCX image output cannot be read safely.") from exc
    with os.fdopen(descriptor, "rb") as handle:
        opened_stat = os.fstat(handle.fileno())
        if (
            not stat.S_ISREG(opened_stat.st_mode)
            or opened_stat.st_nlink != 1
            or (opened_stat.st_dev, opened_stat.st_ino)
            != (existing_stat.st_dev, existing_stat.st_ino)
        ):
            raise ArchiveSafetyError("DOCX image output changed during validation.")
        existing_data = handle.read(len(data) + 1)
    if existing_data != data:
        raise ArchiveSafetyError("DOCX image output conflicts with extracted bytes.")
    return True


def _docx_image_output(
    path: Path, member: str, data: bytes, prefix: str = "docx"
) -> Path:
    """Create one private image file or verify an exact prior extraction."""
    output_path = path.parent / _docx_image_filename(member, data, prefix)
    if _existing_docx_image_matches(output_path, data):
        return output_path

    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        descriptor = os.open(output_path, flags, 0o600)
    except FileExistsError:
        # A concurrent retry may have completed the same deterministic asset.
        if _existing_docx_image_matches(output_path, data):
            return output_path
        raise ArchiveSafetyError("DOCX image output changed during creation.")
    created_stat = os.fstat(descriptor)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    except BaseException:
        try:
            current_stat = output_path.lstat()
            if (
                stat.S_ISREG(current_stat.st_mode)
                and not stat.S_ISLNK(current_stat.st_mode)
                and (current_stat.st_dev, current_stat.st_ino)
                == (created_stat.st_dev, created_stat.st_ino)
            ):
                output_path.unlink()
        except OSError:
            pass
        raise
    return output_path


def image_store(path: Path, prefix: str) -> StoreImage:
    """Write pictures beside the imported file and return their names."""

    return lambda data, suffix: _docx_image_output(
        path, f"image.{suffix}", data, prefix
    ).name


def _materialize_docx_images(
    html: str, path: Path, archive: zipfile.ZipFile, archive_members: set[str]
) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    extracted_by_member: dict[str, str] = {}
    for image in soup.find_all("img"):
        source = image.get("src")
        if not isinstance(source, str):
            continue
        member = _docx_image_member(source, archive_members)
        if member is None:
            parsed = split_url(source)
            if parsed is None or not (parsed.scheme or parsed.netloc):
                image.attrs.pop("src", None)
            continue
        if member not in extracted_by_member:
            data = read_zip_member(
                archive,
                member,
                max_bytes=MAX_DOCX_IMAGE_BYTES,
            )
            extracted_by_member[member] = _docx_image_output(path, member, data).name
        image["src"] = extracted_by_member[member]
    return str(soup)


# Formulas arrive as TeX between ``\( \)``. The default is letters in italics,
# which turns a fraction into two numbers beside each other.
_TEX_FORMULAS = "--mathjax"


def _materialize_pandoc_media(html: str, path: Path, media: Path) -> str:
    """Move the pictures that Pandoc took out of an ODT or RTF beside it."""

    soup = BeautifulSoup(html, "html.parser")
    prefix = path.suffix.lower().removeprefix(".")
    for image in soup.find_all("img"):
        source = str(image.get("src") or "")
        if source.startswith(("http://", "https://", "//", "data:")):
            continue
        extracted = Path(source).resolve()
        if extracted.is_relative_to(media.resolve()) and extracted.is_file():
            data = extracted.read_bytes()
            stored = _docx_image_output(path, extracted.name, data, prefix)
            image["src"] = stored.name
        else:
            # Never let a document name another file of this computer.
            image.attrs.pop("src", None)
    return str(soup)


def _unread_content(path: Path, html: str) -> list[ReferenceRepair]:
    """Name what Pandoc is known to pass over in ODT and RTF."""

    if path.suffix.lower() == ".rtf":
        # Word writes ``{\\footnote``, which is read; the starred form is not.
        count = path.read_bytes().count(b"{\\*\\footnote")
        return [ReferenceRepair("footnote_missing")] * count
    if path.suffix.lower() != ".odt":
        return []
    formulas: list[str] = []
    with zipfile.ZipFile(path) as archive:
        for name in validate_zip_archive(archive):
            if not name.endswith("/content.xml"):
                continue
            content = read_zip_member(archive, name).decode("utf-8", errors="ignore")
            # Only the formulas are read, which the tolerant reader finds.
            soup = BeautifulSoup(
                re.sub(r"^\s*<\?xml[^>]*>", "", content), "html.parser"
            )
            formulas.extend(
                math_to_tex(math) or ""
                for math in soup.find_all(True)
                if local_name(math) == "math"
            )
    return _missing_formulas(formulas, html)


def _missing_formulas(formulas: list[str], html: str) -> list[ReferenceRepair]:
    """Name the formulas that did not arrive. How many did is certain, which is not."""

    def characters(tex: str) -> str:
        return "".join(filter(str.isalnum, re.sub(r"\\[A-Za-z]+", "", tex)))

    if 'class="math' not in html:
        return [
            ReferenceRepair("equation_missing", excerpt=readable_excerpt(tex))
            for tex in formulas
        ]
    arrived = [
        characters(tag.get_text())
        for tag in BeautifulSoup(html, "html.parser").find_all("span", class_="math")
    ]
    count = len(formulas) - len(arrived)
    for tex in list(formulas):
        if characters(tex) in arrived:
            arrived.remove(characters(tex))
            formulas.remove(tex)
    if len(formulas) != count:
        formulas = [""] * count
    return [
        ReferenceRepair("equation_missing", excerpt=readable_excerpt(tex))
        for tex in formulas
    ]


def _drop_repeated_title(soup: BeautifulSoup) -> None:
    """Pandoc's title block must not say again what a heading of the text says."""

    header = soup.find(id="title-block-header")
    title = header.find(class_="title") if header else None
    if header is None or title is None:
        return
    wanted = " ".join(title.get_text().split()).casefold()
    if any(
        " ".join(heading.get_text().split()).casefold() == wanted
        for heading in soup.find_all(re.compile("^h[1-6]$"))
        if heading is not title
    ):
        title.decompose()


def _normalize_xhtml_namespaces(soup: BeautifulSoup) -> None:
    """HTML's tolerant reader still needs XML's namespace aliases resolved."""
    scopes: dict[int, dict[str, str]] = {}
    for node in soup.find_all(True):
        namespaces = dict(scopes.get(id(node.parent), {}))
        namespaces.update(
            (name.removeprefix("xmlns:"), str(value))
            for name, value in node.attrs.items() if name.startswith("xmlns:")
        )
        scopes[id(node)] = namespaces
        prefix, separator, local = node.name.partition(":")
        if separator and namespaces.get(prefix) == "http://www.w3.org/1999/xhtml":
            node.name = local
        for name in list(node.attrs):
            prefix, separator, local = name.partition(":")
            if separator and namespaces.get(prefix) == "http://www.idpf.org/2007/ops":
                value = node.attrs.pop(name)
                node[f"epub:{local}"] = value


class HtmlEpubParser:
    def __init__(self, file_path: str, user_id: int | None, llm_service, settings: dict | None = None):
        self.file_path = file_path
        self.user_id = user_id
        self.llm_service = llm_service
        self.settings = settings or {}
        self.metrics = {}
        self.import_repairs: tuple[ReferenceRepair, ...] = ()

    def _read_html_file(self, path: Path) -> str:
        text, guessed = decode_source(path.read_bytes(), html=True)
        self.import_repairs = guessed_encoding(guessed)
        return text

    def _read_epub(
        self, path: Path, repairs: list[ReferenceRepair] | None = None
    ) -> str:
        repairs = [] if repairs is None else repairs
        container_ns = {"container": "urn:oasis:names:tc:opendocument:xmlns:container"}
        opf_ns = {"opf": "http://www.idpf.org/2007/opf"}
        with zipfile.ZipFile(path) as archive:
            archive_names = set(validate_zip_archive(archive))
            spine_members = []
            try:
                container = parse_safe_xml(read_zip_member(archive, "META-INF/container.xml"))
                rootfile = container.find(".//container:rootfile", container_ns)
                opf_path = rootfile.attrib.get("full-path") if rootfile is not None else None
                if not opf_path or opf_path not in archive_names:
                    raise ValueError("EPUB package document is missing.")
                package = parse_safe_xml(read_zip_member(archive, opf_path))
                if package.tag != f"{{{opf_ns['opf']}}}package" or package.get("version") not in {"2.0", "3.0"}:
                    raise ValueError("Unsupported EPUB package version or namespace.")
                manifest_items = package.findall("opf:manifest/opf:item", opf_ns)
                manifest = {
                    item.attrib.get("id"): item
                    for item in manifest_items
                    if item.attrib.get("id")
                }
                if len(manifest) != len(manifest_items):
                    raise ValueError("EPUB manifest identifiers are missing or duplicated.")
                for itemref in package.findall("opf:spine/opf:itemref", opf_ns):
                    item = manifest.get(itemref.attrib.get("idref"))
                    seen = set()
                    while item is not None and item.attrib.get("media-type") != "application/xhtml+xml":
                        fallback = item.attrib.get("fallback")
                        if not fallback or fallback in seen:
                            raise ValueError("EPUB spine content has no supported XHTML fallback.")
                        seen.add(fallback)
                        item = manifest.get(fallback)
                    if item is None:
                        raise ValueError("EPUB spine references an unknown manifest item.")
                    href = urlparse(item.attrib.get("href", ""))
                    if href.scheme or href.netloc or not href.path or href.path.startswith("/"):
                        raise ValueError("EPUB spine requires local content.")
                    member = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), unquote(href.path)))
                    if member not in archive_names:
                        raise ValueError("EPUB reading-order document is missing.")
                    if member in spine_members:
                        raise ValueError("EPUB reading order repeats a document.")
                    spine_members.append(member)
            except ArchiveSafetyError:
                raise
            except (AttributeError, KeyError, ParseError, ValueError) as exc:
                raise ValueError("EPUB package or reading order is invalid.") from exc

            if not spine_members:
                raise ValueError("EPUB contains no supported reading-order documents.")

            documents = []
            member_indexes = {}
            for index, member in enumerate(spine_members, start=1):
                try:
                    source = read_zip_member(
                        archive,
                        member,
                        max_bytes=MAX_ARCHIVE_HTML_BYTES,
                    )
                except KeyError as exc:
                    raise ValueError("EPUB reading-order document is missing.") from exc
                soup = BeautifulSoup(source, "html.parser")
                _normalize_xhtml_namespaces(soup)
                body = soup.body or soup
                name_anchors(body)
                # Navigation is structural evidence, not duplicate book content.
                for nav in body.find_all("nav"):
                    if set(str(nav.get("epub:type", "")).split()) & {"toc", "page-list", "landmarks"}:
                        nav.decompose()
                prepare_content(body, repairs)
                fragment = BeautifulSoup(body.decode_contents(), "html.parser")
                wrapper = fragment.new_tag("section", id=f"epub-document-{index}")
                wrapper["data-epub-source"] = member
                for attribute in ("lang", "xml:lang", "dir", "epub:type", "role"):
                    value = body.get(attribute) or (soup.html.get(attribute) if soup.html else None)
                    if value:
                        wrapper[attribute] = value
                if body.get("id"):
                    wrapper["data-epub-body-id"] = body["id"]
                for child in list(fragment.contents):
                    wrapper.append(child.extract())
                fragment.append(wrapper)
                member_indexes[member] = index
                documents.append((member, index, fragment))

            id_map = {}
            for member, index, fragment in documents:
                wrapper = fragment.section
                body_id = wrapper.attrs.pop("data-epub-body-id", None)
                if body_id:
                    id_map[(member, body_id)] = wrapper["id"]
                for node in fragment.find_all(id=True):
                    if node is wrapper:
                        continue
                    old_id = str(node.get("id") or "")
                    new_id = f"epub-{index}-{old_id}"
                    if not SAFE_TOKEN_RE.fullmatch(new_id):
                        new_id = f"epub-{index}-id-{hashlib.sha256(old_id.encode()).hexdigest()}"
                    # A repeated id gets a name of its own when the book is
                    # complete; links lead to its first place.
                    id_map.setdefault((member, old_id), new_id)
                    node["id"] = new_id

            extracted_by_member = {}
            for member, index, fragment in documents:
                for image in fragment.find_all("img"):
                    source = str(image.get("src") or "").strip()
                    parsed = split_url(source)
                    if not source or parsed is None or parsed.scheme or source.startswith("//"):
                        continue
                    resource_member = posixpath.normpath(
                        posixpath.join(posixpath.dirname(member), unquote(parsed.path))
                    )
                    if resource_member not in archive_names:
                        continue
                    if resource_member not in extracted_by_member:
                        data = read_zip_member(archive, resource_member)
                        digest = hashlib.sha256(data).hexdigest()[:12]
                        filename = f"epub_{digest}_{Path(resource_member).name}"
                        output_path = path.parent / filename
                        output_path.write_bytes(data)
                        try:
                            uploads_relative = output_path.resolve().relative_to(
                                uploads_root()
                            )
                            extracted_by_member[resource_member] = "/uploads/" + uploads_relative.as_posix()
                        except (RuntimeError, ValueError):
                            extracted_by_member[resource_member] = filename
                    image["src"] = extracted_by_member[resource_member]

                for anchor in fragment.find_all("a", href=True):
                    href = str(anchor.get("href") or "")
                    parsed = split_url(href)
                    if parsed is None:
                        anchor["href"] = MISSING_TARGET
                        continue
                    if parsed.scheme or href.startswith("//"):
                        continue
                    target_member = member
                    if parsed.path:
                        target_member = posixpath.normpath(
                            posixpath.join(posixpath.dirname(member), unquote(parsed.path))
                        )
                    target_id = unquote(parsed.fragment)
                    if target_id and (target_member, target_id) in id_map:
                        anchor["href"] = "#" + id_map[(target_member, target_id)]
                    elif not target_id and target_member in member_indexes:
                        anchor["href"] = f"#epub-document-{member_indexes[target_member]}"
                    else:
                        # It leads nowhere in this book. The finished document
                        # keeps its text and reports it.
                        anchor["href"] = MISSING_TARGET

            fragments = []
            for member, index, fragment in documents:
                fragments.append(str(fragment))
            return "\n".join(fragments)

    def _pandoc_convert(self, path: Path) -> str:
        try:
            import pypandoc
        except ImportError as exc:
            raise RuntimeError("Pandoc support is required for this document type.") from exc

        if path.suffix.lower() == ".docx":
            try:
                with zipfile.ZipFile(path) as archive:
                    archive_members = set(validate_zip_archive(archive))
                    # A standalone page carries Title, Subtitle, Author and
                    # Date, which Pandoc reads as metadata and not as text.
                    html = pypandoc.convert_file(
                        str(path),
                        to="html",
                        format=None,
                        extra_args=["--sandbox", "--standalone", _TEX_FORMULAS],
                    )
                    return _materialize_docx_images(
                        html,
                        path,
                        archive,
                        archive_members,
                    )
            except zipfile.BadZipFile as exc:
                raise ArchiveSafetyError(
                    "DOCX package is not a valid ZIP archive."
                ) from exc

        if path.suffix.lower() == ".odt":
            with zipfile.ZipFile(path) as archive:
                validate_zip_archive(archive)
        with tempfile.TemporaryDirectory() as media:
            html = pypandoc.convert_file(
                str(path),
                to="html",
                format=None,
                extra_args=[
                    "--sandbox",
                    f"--extract-media={media}",
                    _TEX_FORMULAS,
                ],
            )
            return _materialize_pandoc_media(html, path, Path(media))

    def _text_fallback(self, path: Path) -> str:
        text, guessed = decode_source(path.read_bytes(), html=False)
        self.import_repairs = guessed_encoding(guessed)
        paragraphs = [line.strip() for line in text.splitlines() if line.strip()]
        return "\n".join(f"<p>{escape(line)}</p>" for line in paragraphs) or "<p></p>"

    def _normalize_html(
        self, html: str, path: Path, repairs: list[ReferenceRepair]
    ) -> str:
        soup = BeautifulSoup(html or "", "html.parser")
        _drop_repeated_title(soup)
        body = soup.body or soup
        prepare_content(body, repairs)
        settle_images(body, path.parent, image_store(path, "html"), repairs)
        if repairs and not body.get_text(strip=True) and body.find("img") is None:
            raise ValueError(
                "Nothing readable could be imported from this file. It holds only "
                "content that cannot be kept, such as drawings or form fields."
            )
        prepare_imported_references(soup)
        body = soup.body
        if body is not None:
            return body.decode_contents().strip()
        return str(soup).strip()

    def process(self):
        path = Path(self.file_path)
        suffix = path.suffix.lower()
        repairs: list[ReferenceRepair] = []
        if suffix in {".html", ".htm"}:
            html = self._read_html_file(path)
        elif suffix == ".epub":
            html = self._read_epub(path, repairs)
        elif suffix in {".docx", ".odt", ".rtf"}:
            html = self._pandoc_convert(path)
            repairs.extend(_unread_content(path, html))
        else:
            html = self._text_fallback(path)
        html = self._normalize_html(html, path, repairs)
        self.import_repairs = (*self.import_repairs, *repairs)
        return "COMPLETED", html
