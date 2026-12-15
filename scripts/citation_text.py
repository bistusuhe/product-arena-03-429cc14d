"""Single positional scanner for inventory, relabeling and post-write checks."""
import re
import unicodedata
from collections import Counter, defaultdict
from ref_core import normalized_text, normalized_doi, sha256_bytes

NUMERIC_RE = re.compile(r"([\[\［])(\d+(?:\s*(?:[-–—,，;；])\s*\d+)*)([\]\］])")
PANDOC_RE = re.compile(r"\[([^\]\n]*@[A-Za-z0-9_:.#$%&+?<>~/-]+[^\]\n]*)\]")
AT_KEY_RE = re.compile(r"@([A-Za-z0-9_:.#$%&+?<>~/-]+)")
RANGE_RE = re.compile(r"^(\d+)\s*[-–—]\s*(\d+)$")
REFERENCE_HEADINGS = {
    "references", "reference", "bibliography", "referencelist",
    "参考文献", "参考文献列表", "引用文献", "文献列表",
}

def heading_info(line):
    stripped = line.lstrip()
    markdown = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", stripped)
    if markdown:
        return len(markdown.group(1)), markdown.group(2).strip()
    latex = re.match(r"^\\(section|subsection|subsubsection)\*?\{([^}]*)\}", stripped)
    if latex:
        level = {"section": 1, "subsection": 2, "subsubsection": 3}[latex.group(1)]
        return level, latex.group(2).strip()
    return None


def is_reference_heading(title):
    normalized = unicodedata.normalize("NFKC", title).casefold()
    normalized = "".join(char for char in normalized if char.isalnum())
    return normalized in REFERENCE_HEADINGS



def numeric_parts(content):
    numbers = []
    for token in re.split(r"[,，;；]", content):
        token = token.strip()
        range_match = RANGE_RE.match(token)
        if range_match:
            start, end = map(int, range_match.groups())
            if end < start or end - start > 1000:
                raise ValueError("Invalid or excessive numeric citation range: " + token)
            numbers.extend(range(start, end + 1))
        elif token.isdigit():
            numbers.append(int(token))
        else:
            raise ValueError("Invalid numeric citation: " + content)
    return numbers


def compress_numbers(numbers):
    ordered = sorted(set(numbers))
    groups = []
    index = 0
    while index < len(ordered):
        end = index
        while end + 1 < len(ordered) and ordered[end + 1] == ordered[end] + 1:
            end += 1
        length = end - index + 1
        if length >= 3:
            groups.append(str(ordered[index]) + "-" + str(ordered[end]))
        else:
            groups.extend(str(number) for number in ordered[index:end + 1])
        index = end + 1
    return ", ".join(groups)



LABEL = re.compile(r"^\s*(?:[\[［](\d+)[\]］]|(\d+)[.．、)])\s*(\S.*)$")
CITE = re.compile(r"\\(?:[A-Za-z]*cite[A-Za-z]*)\*?(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}", re.I)
PROTECTED = re.compile(
    r"(?P<code>(?<!`)(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`))"
    r"|(?P<math>\$\$.*?\$\$|(?<!\\)\$[^$\r\n]*?(?<!\\)\$|\\\(.*?\\\)|\\\[.*?\\\])"
    r"|(?P<link>!?\[[^\]\n]*\](?:\([^)\n]*\)|\[[^\]\n]*\])|https?://[^\s]+|<[/!A-Za-z][^>]*>)"
    r"|(?P<latex>\\[a-zA-Z@]+\*?(?:\[[^\]]*\])+(?:\{[^}]*\})?)"
    r"|(?P<escaped>\\\[[^\]]*\])")
CANDIDATE_YEAR = re.compile(r"(?:[A-Za-zÀ-ž一-鿿][\w.-]{0,80}(?:\s+et al\.)?\s*[\(（]\s*|"
                            r"[\(（][^\n()（）]{1,70}?[,，]\s*)(?:18|19|20|21)\d\d[a-z]?\s*[)）;；]")
ENV = re.compile(r"\\begin\{(equation\*?|align\*?|gather\*?|verbatim|lstlisting|minted|displaymath|math)\}")
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+", re.I)


def protected_lines(lines):
    """Yield masked view plus exclusions. Mask lengths equal original character lengths."""
    fence, close = None, None
    numeric_links = set()
    for line in lines:
        definition = re.match(r"^ {0,3}\[(\d+)\]:\s*\S", line)
        if definition:
            numeric_links.add(definition[1])
    for index, full in enumerate(lines, 1):
        line = full.rstrip("\r\n")
        mask, excluded = list(line), []

        def hide(start, end, kind):
            mask[start:end] = [" "] * (end-start)
            if NUMERIC_RE.search(line[start:end]) or "@" in line[start:end]:
                excluded.append(dict(line=index, column=start+1, kind=kind, raw=line[start:end]))

        if fence:
            if re.fullmatch(r"\s*" + re.escape(fence[0]) + "{%d,}" % len(fence) + r"\s*", line):
                fence = None
            hide(0, len(line), "fence")
        elif not close and FENCE.match(line):
            fence = FENCE.match(line)[1]
            hide(0, len(line), "fence")
        elif re.match(r"^\s*(?:\[(?!\^)[^]]+\]:|%)", line):
            hide(0, len(line), "definition_or_comment")
        else:
            pos = 0
            if close:
                end = line.find(close)
                pos = len(line) if end < 0 else end + len(close)
                hide(0, pos, "continued_block")
                if end >= 0:
                    close = None
            while pos < len(line):
                env = ENV.search(line, pos)
                inline = PROTECTED.search(line, pos)
                block = re.search(r"<!--|\$\$|\\\[", line[pos:])
                options = []
                if inline:
                    options.append((inline.start(), "inline", inline))
                if env:
                    options.append((env.start(), "env", env))
                if block:
                    options.append((pos + block.start(), "block", block))
                if not options:
                    break
                # A stand-alone double dollar is a block opener, not an empty inline formula.
                start, kind, match = min(options, key=lambda x: (x[0], x[1] == "inline"))
                if kind == "inline":
                    pos = match.end()
                    if match.lastgroup == "latex" and CITE.fullmatch(match.group()):
                        continue
                    if match.lastgroup == "link":
                        # Two adjacent numbers are not a Markdown reference link
                        # unless the document actually defines that destination.
                        adjacent = re.fullmatch(r"\[\d+\]\[(\d+)\]",match.group())
                        if adjacent and adjacent[1] not in numeric_links:
                            pos = match.start()+match.group().index("]")+1
                            continue
                    hide(start, pos, match.lastgroup)
                else:
                    closing = ("\\end{" + match[1] + "}" if kind == "env" else
                               {"<!--":"-->", "$$":"$$", "\\[":"\\]"}[match.group()])
                    end = line.find(closing, start+len(match.group()))
                    if end < 0:
                        pos, close = len(line), closing
                    else:
                        pos = end+len(closing)
                    hide(start, pos, kind)
        yield "".join(mask), excluded, bool(fence or close)


def scan(text, source):
    lines = text.splitlines(keepends=True)
    citations, labels, exclusions, issues = [], [], [], []
    section, reflevel, region, active, opened = "", None, 0, None, False
    for n, (visible, hidden, opened) in enumerate(protected_lines(lines), 1):
        line = lines[n-1].rstrip("\r\n")
        exclusions.extend(dict(x, source=str(source)) for x in hidden)
        heading = heading_info(visible)
        if not heading and is_reference_heading(visible.strip()):
            heading = (1, visible.strip())
        if re.match(r"^\s*\\begin\{thebibliography\}", visible):
            reflevel, active, region = 0, None, region+1
            continue
        if re.match(r"^\s*\\end\{thebibliography\}", visible):
            reflevel, active = None, None
            continue
        if heading:
            level, section = heading
            if is_reference_heading(section):
                reflevel, active, region = level, None, region+1
                continue
            if reflevel is not None and level <= reflevel:
                reflevel, active = None, None
            elif reflevel is not None:
                active, region = None, region+1
                continue
        if reflevel is not None and re.match(r"^\s*\[\^[^]]+\]:",visible):
            issues.append(dict(type="unparsed_bibliography_line",source=str(source),line=n,
                               reason="footnote_in_bibliography_requires_boundary_review"))
            active=None
            continue
        if reflevel is not None:
            lab = LABEL.match(line) if visible.strip() else None
            if lab:
                group = 1 if lab[1] else 2
                active = dict(source=str(source), number=int(lab[group]), line=n, end_line=n,
                              text=lab[3], column=lab.start(group)+1, width=len(lab[group]), region=region)
                labels.append(active)
            elif active and line.strip() and (line[0].isspace() or active["end_line"] == n-1):
                active["end_line"] = n
                active["text"] += "\n" + line
            elif line.strip():
                issues.append(dict(type="unparsed_bibliography_line", line=n, source=str(source)))
                active = None
            continue
        mask = list(visible)

        def capture(match, style, **values):
            start, end = match.span()
            citations.append(dict(source=str(source), line=n, column=start+1, section=section,
                                  raw=line[start:end], style=style, **values))
            mask[start:end] = [" "] * (end-start)

        for m in CITE.finditer(visible):
            capture(m, "latex", keys=[v.strip() for v in m[1].split(",") if v.strip()])
        for m in PANDOC_RE.finditer("".join(mask)):
            capture(m, "pandoc", keys=AT_KEY_RE.findall(m[1]))
        for m in NUMERIC_RE.finditer("".join(mask)):
            # An identifier next to brackets is ambiguous in unmarked technical text.
            if re.search(r"[A-Za-z_]$", line[:m.start()]) or re.search(r"[A-Za-z_]\d+$", line[:m.start()]):
                exclusions.append(dict(kind="possible_index", line=n, column=m.start()+1,
                                       raw=m.group(), source=str(source)))
                issues.append(dict(type="ambiguous_brackets", line=n, column=m.start()+1, source=str(source)))
                continue
            try:
                numbers = numeric_parts(m[2])
                if min(numbers) < 1:
                    raise ValueError("nonpositive label")
            except ValueError as exc:
                issues.append(dict(type="invalid_numeric_range", line=n, source=str(source), message=str(exc)))
                continue
            capture(m, "numeric", numbers=numbers)
        for m in CANDIDATE_YEAR.finditer("".join(mask)):
            issues.append(dict(type="author_year_requires_review", source=str(source), line=n,
                               column=m.start()+1, section=section, raw=m.group()))
    if opened:
        issues.append(dict(type="unterminated_protected_block", source=str(source)))
    citations.sort(key=lambda c: (c["line"], c["column"]))
    return citations, labels, exclusions, issues


def assign_sites(citations):
    seen = Counter()
    for site in citations:
        key = "\0".join([site["section"], site["style"], site["raw"]])
        seen[key] += 1
        site["citation_id"] = "C" + sha256_bytes((key + "\0" + str(seen[key])).encode())[:16]


def match_reference_labels(labels, records):
    """Retrieve broadly but resolve only discrete titles corroborated by metadata."""
    label_map, matches = {}, []
    counts = Counter(x["number"] for x in labels)
    for label in labels:
        text = label["text"]
        dois = {normalized_doi(x) for x in DOI.findall(text)}
        no_doi = DOI.sub("", text)
        haystack = normalized_text(no_doi)
        years = set(re.findall(r"(?<!\d)(?:18|19|20|21)\d{2}(?!\d)", no_doi))
        # Only punctuation-delimited spans are complete titles. Whitespace alone
        # is never an end boundary, even for a unique library substring.
        parts = re.split(r"[.。;；!?！？\n]+|\[[A-Za-z/]+\]", no_doi)
        normalized_parts = [normalized_text(x) for x in parts]
        candidates, resolved, conflicts = [], [], []
        for row in records:
            title, doi = row["normalized_title"], row["doi"]
            exact_doi = row["doi_syntax_valid"] and doi in dois
            if not (title and title in haystack) and not exact_doi:
                continue
            rid = row["record_id"]
            candidates.append(rid)
            problems = []
            if dois and doi and dois != {doi}:
                problems.append("doi")
            if years and row["year"] and years != {row["year"]}:
                problems.append("year")
            exact = title and normalized_parts.count(title) == 1
            prefix = " ".join(parts[:normalized_parts.index(title)]) if exact else ""
            author = row["normalized_authors"][0] if row["normalized_authors"] else ""
            tokens = [normalized_text(x) for x in re.findall(r"[\w'-]+", prefix)]
            # Substrings of another surname or a coauthor are not corroboration.
            first_author = bool(author and tokens and
                                (tokens[0] == author or
                                 normalized_text(prefix.split(",")[0]) == row["normalized_authors_full"][0]))
            if prefix.strip() and author and not first_author:
                problems.append("author")
            if not exact:
                problems.append("title_requires_confirmation")
            elif row["venue"]:
                # Only infer a venue from an explicit Title. Venue, YYYY pattern.
                # Abbreviations and aliases require review, never automatic replacement.
                rest = [v.strip() for v in parts[normalized_parts.index(title)+1:] if v.strip()]
                venue = re.match(r"^([^,，]+)[,，]\s*(?:18|19|20|21)\d\d\b",rest[0]) if rest else None
                if venue and normalized_text(venue[1]) != normalized_text(row["venue"]):
                    problems.append("venue_requires_confirmation")
            if not (exact_doi or (first_author and row["year"] in years)):
                problems.append("insufficient_corroboration")
            if problems:
                conflicts.append(dict(record_id=rid, reasons=problems))
            else:
                resolved.append(rid)
        number = label["number"]
        match = dict(source=label["source"], line=label["line"], number=number,
                     record_ids=resolved, candidate_record_ids=candidates, conflicts=conflicts,
                     duplicate_label=counts[number] > 1)
        if len(resolved) == 1 and counts[number] == 1 and number > 0:
            label_map[number] = resolved[0]
        else:
            match["note"] = "Duplicate, missing, contradictory or insufficient identity evidence"
        matches.append(match)
    return label_map, matches


def first_numbers(citations):
    return list(dict.fromkeys(n for site in citations for n in site.get("numbers", [])))


def sequence_issues(citations, labels, label_map):
    order = first_numbers(citations)
    physical = [x["number"] for x in labels]
    issues = []
    if order != list(range(1, len(order)+1)):
        issues.append(dict(type="first_appearance_numbering", observed=order))
    if physical != sorted(physical):
        issues.append(dict(type="reference_label_order", observed=physical))
    for name, series in (("citation_number_gaps", order), ("reference_label_gaps", physical)):
        prev, gaps = 0, []
        for value in sorted(set(series)):
            if value > prev+1:
                gaps.append([prev+1, value-1])
            prev = value
        if gaps:
            issues.append(dict(type=name, intervals=gaps))
    duplicates = sorted(n for n, count in Counter(physical).items() if count > 1)
    if duplicates:
        issues.append(dict(type="duplicate_reference_labels", numbers=duplicates))
    reverse = defaultdict(list)
    for n, rid in label_map.items():
        reverse[rid].append(n)
    for rid, numbers in reverse.items():
        if len(numbers) > 1:
            issues.append(dict(type="multiple_labels_for_record", record_id=rid, numbers=numbers))
    for n in sorted(set(physical)-set(order)):
        issues.append(dict(type="uncited_reference_label", number=n))
    return issues
