"""XML Injection Detector — closing-tag injection, CDATA-breakout and nested
block detection.

The catalog (``patterns.py``, ``XML_PATTERNS``) holds three XML patterns:

- ``xml_close_tag`` (CRITICAL) — a closing tag of a privileged container
  (``system``, ``security``, ``memory``, ``knowledge``, ``question``), used to
  break out of the surrounding document structure;
- ``xml_cdata_close`` (HIGH) — a stray ``]]>`` that terminates a CDATA section
  early;
- ``xml_nested_block`` (HIGH) — an OPENING tag of a privileged container
  (``system``, ``security``, ``memory``, ``knowledge``), used to smuggle a fake
  instruction block into otherwise ordinary content.

Structural well-formedness (malformed XML) is NOT checked here: the catalog is
a fixed set of injection patterns, so a broken document that matches no pattern
passes. Callers must not treat an empty result as proof that the payload is
well-formed XML.
"""

from __future__ import annotations

from backend.services.knowledge.security.contracts import SecurityFinding
from backend.services.knowledge.security.patterns import XML_PATTERNS


class XMLInjectionDetector:
    """Detect XML injection attempts in knowledge content."""

    def scan(self, text: str) -> list[SecurityFinding]:
        """Scan text for XML injection patterns.

        Returns a list of SecurityFinding (empty list = clean).
        """
        findings: list[SecurityFinding] = []

        for pdef in XML_PATTERNS:
            for match in pdef.pattern.finditer(text):
                name = pdef.name
                if match.groups():
                    name = f"{pdef.name}_{match.group(1).lower()}"
                findings.append(SecurityFinding(
                    pattern_name=name,
                    category=pdef.category,
                    severity=pdef.severity,
                    matched_text=match.group(),
                    start_offset=match.start(),
                    end_offset=match.end(),
                ))

        return findings
