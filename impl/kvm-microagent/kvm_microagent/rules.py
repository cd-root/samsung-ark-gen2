"""JSON-driven policy configuration and deterministic rule evaluation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import AspectClass, ClassifiedTiming, TargetSpec

VALID_MODES = {"multiview", "single_input"}
VALID_FOCUS_VALUES = {"Screen1", "Screen2", "keep", ""}
VALID_USB_POLICIES = {"follow_focus", "keep", "tizen"}

# Stock & proven overlay Ark Gen 2 landscape layout IDs that declare ScreenCount >= 2
# and are valid SavedPreview / ExternalLaunch targets (from extracted/layouts/ & impl/MVLayout2Screen.stacked.json).
# Note: L_SINGLEVIEW_Screen1 / L_SINGLEVIEW_Screen2 omit ScreenCount (ScreenType.Invalid == 0 in
# MVLayoutSingleView.json), breaking SavedPreview ParsingSavedData/MakeAllocList loops; use mode="single_input".
KNOWN_ARK_LAYOUT_IDS = {
    "",
    "L_Screen2_DEFAULT_LL",
    "L_Screen2_LS_LL",
    "L_Screen2_SL_LL",
    "L_PIP_LS_TOPLEFT_LL",
    "L_PIP_LS_TOPRIGHT_LL",
    "L_PIP_LS_BOTTOMLEFT_LL",
    "L_PIP_LS_BOTTOMRIGHT_LL",
    "L_PIP_SL_TOPLEFT_LL",
    "L_PIP_SL_TOPRIGHT_LL",
    "L_PIP_SL_BOTTOMLEFT_LL",
    "L_PIP_SL_BOTTOMRIGHT_LL",
    "L_ULTRAWIDE_SCREEN2_LS_TOP_LL",
    "L_ULTRAWIDE_SCREEN2_LS_BOTTOM_LL",
}


@dataclass(frozen=True)
class SourceCondition:
    """Match predicate for a single physical PC source."""

    aspect_classes: Tuple[AspectClass, ...] = ()
    min_width: Optional[int] = None
    max_width: Optional[int] = None
    min_height: Optional[int] = None
    max_height: Optional[int] = None
    min_refresh_hz: Optional[int] = None

    def matches(self, classified: Optional[ClassifiedTiming]) -> bool:
        if classified is None:
            return False
        if self.aspect_classes and classified.aspect_class not in self.aspect_classes:
            return False
        t = classified.timing
        if self.min_width is not None and t.width < self.min_width:
            return False
        if self.max_width is not None and t.width > self.max_width:
            return False
        if self.min_height is not None and t.height < self.min_height:
            return False
        if self.max_height is not None and t.height > self.max_height:
            return False
        if self.min_refresh_hz is not None and t.refresh_hz < self.min_refresh_hz:
            return False
        return True


@dataclass(frozen=True)
class PolicyRule:
    """Priority-ordered rule mapping observed per-PC timings to a TargetSpec."""

    rule_id: str
    priority: int
    when: Dict[str, SourceCondition]
    target: TargetSpec

    def matches(self, classifications: Dict[str, ClassifiedTiming]) -> bool:
        for source, cond in self.when.items():
            if not cond.matches(classifications.get(source)):
                return False
        return True


@dataclass(frozen=True)
class AgentConfig:
    """Top-level microagent configuration with safety guard defaults."""

    name: str
    sources: Tuple[str, ...]
    armed: bool = False  # Owner-armed flag: strictly False (dry-run) by default.
    debounce_ms: int = 1500
    no_signal_debounce_ms: int = 4000
    manual_override_cooldown_ms: int = 30000
    respect_active_control_mode: bool = True
    respect_popup_or_osd: bool = True
    max_transitions_per_minute: int = 8  # Circuit breaker threshold
    max_consecutive_errors: int = 3
    saved_preview_index: int = 1  # Slot 0 on real Ark is owner preset "My Multi View 1"
    saved_preview_name: str = "ArkMicroagentManaged"
    rules: Tuple[PolicyRule, ...] = field(default_factory=tuple)


def _validate_kvm_policy(policy: str, sources: Tuple[str, ...], rule_id: str) -> None:
    if policy in VALID_USB_POLICIES:
        return
    if policy.startswith("explicit:"):
        src = policy.split(":", 1)[1]
        if src not in sources:
            raise ValueError(f"Rule '{rule_id}': explicit KVM source '{src}' not in configured sources {sources}")
        return
    raise ValueError(f"Rule '{rule_id}': invalid kvm_usb_policy '{policy}'")


def load_config_dict(raw: Dict[str, Any]) -> AgentConfig:
    """Validate and construct an AgentConfig from a parsed JSON dict."""
    if not isinstance(raw, dict):
        raise ValueError("Config root must be a JSON object")

    sources_raw = raw.get("sources")
    if not isinstance(sources_raw, list) or not sources_raw or not all(isinstance(s, str) and s for s in sources_raw):
        raise ValueError("'sources' must be a non-empty list of source names (e.g. ['DisplayPort', 'HDMI2'])")
    sources = tuple(sources_raw)

    debounce_ms = int(raw.get("debounce_ms", 1500))
    no_signal_debounce_ms = int(raw.get("no_signal_debounce_ms", 4000))
    manual_override_cooldown_ms = int(raw.get("manual_override_cooldown_ms", 30000))
    max_tpm = int(raw.get("max_transitions_per_minute", 8))
    max_errs = int(raw.get("max_consecutive_errors", 3))
    saved_preview_index = int(raw.get("saved_preview_index", 1))
    if debounce_ms < 0 or no_signal_debounce_ms < 0 or manual_override_cooldown_ms < 0:
        raise ValueError("Debounce and cooldown values must be non-negative")
    if max_tpm <= 0 or max_errs <= 0:
        raise ValueError("Circuit-breaker thresholds must be positive")
    if saved_preview_index < 0:
        raise ValueError("saved_preview_index must be non-negative")

    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise ValueError("'rules' must be a non-empty list")

    parsed_rules: List[PolicyRule] = []
    seen_ids = set()
    for item in rules_raw:
        if not isinstance(item, dict) or "id" not in item or "target" not in item:
            raise ValueError("Each rule must be an object containing 'id' and 'target'")
        rule_id = str(item["id"]).strip()
        if not rule_id:
            raise ValueError("Rule 'id' must be non-empty")
        if rule_id in seen_ids:
            raise ValueError(f"Duplicate rule id '{rule_id}'")
        seen_ids.add(rule_id)

        priority = int(item.get("priority", 100))
        when_raw = item.get("when", {})
        if not isinstance(when_raw, dict):
            raise ValueError(f"Rule '{rule_id}': 'when' must be an object")

        when: Dict[str, SourceCondition] = {}
        for src, pred in when_raw.items():
            if src not in sources:
                raise ValueError(f"Rule '{rule_id}': condition source '{src}' not in configured sources {sources}")
            if not isinstance(pred, dict):
                raise ValueError(f"Rule '{rule_id}': condition for '{src}' must be an object")
            classes_raw = pred.get("aspect_classes", [])
            classes = tuple(AspectClass(c) for c in classes_raw)
            when[src] = SourceCondition(
                aspect_classes=classes,
                min_width=pred.get("min_width"),
                max_width=pred.get("max_width"),
                min_height=pred.get("min_height"),
                max_height=pred.get("max_height"),
                min_refresh_hz=pred.get("min_refresh_hz"),
            )

        tgt = item["target"]
        if not isinstance(tgt, dict) or "mode" not in tgt:
            raise ValueError(f"Rule '{rule_id}': 'target' must be an object containing 'mode'")
        mode = str(tgt["mode"])
        if mode not in VALID_MODES:
            raise ValueError(f"Rule '{rule_id}': invalid mode '{mode}'")

        layout_id = str(tgt.get("layout_id", ""))
        if layout_id not in KNOWN_ARK_LAYOUT_IDS:
            raise ValueError(f"Rule '{rule_id}': unknown or SavedPreview-incompatible Ark layout_id '{layout_id}'")

        slots = tuple(str(s) for s in tgt.get("slots", []))
        for s in slots:
            if s not in sources:
                raise ValueError(f"Rule '{rule_id}': slot source '{s}' not in configured sources {sources}")
        if len(set(slots)) != len(slots):
            raise ValueError(f"Rule '{rule_id}': duplicate source in slots {list(slots)}")
        if mode == "multiview" and not layout_id:
            raise ValueError(f"Rule '{rule_id}': multiview mode requires a non-empty layout_id")
        if mode == "multiview" and not slots:
            raise ValueError(f"Rule '{rule_id}': multiview mode requires at least one slot")

        single_src = str(tgt.get("single_input_source", ""))
        if mode == "single_input":
            if single_src not in sources:
                raise ValueError(f"Rule '{rule_id}': single_input_source '{single_src}' not in configured sources")
            if layout_id or slots:
                raise ValueError(
                    f"Rule '{rule_id}': single_input mode must leave layout_id='' and slots=[]"
                )

        focus_screen = str(tgt.get("focus_screen", "keep"))
        if focus_screen not in VALID_FOCUS_VALUES:
            raise ValueError(f"Rule '{rule_id}': invalid focus_screen '{focus_screen}'")
        if mode == "multiview" and focus_screen == "Screen2" and len(slots) < 2:
            raise ValueError(f"Rule '{rule_id}': focus_screen='Screen2' requires at least 2 slots")

        kvm_usb_policy = str(tgt.get("kvm_usb_policy", "keep"))
        _validate_kvm_policy(kvm_usb_policy, sources, rule_id)

        parsed_rules.append(
            PolicyRule(
                rule_id=rule_id,
                priority=priority,
                when=when,
                target=TargetSpec(
                    rule_id=rule_id,
                    mode=mode,
                    layout_id=layout_id,
                    slots=slots,
                    focus_screen=focus_screen,
                    kvm_usb_policy=kvm_usb_policy,
                    single_input_source=single_src,
                    preserve_boot_kvm=bool(tgt.get("preserve_boot_kvm", False)),
                    notes=str(tgt.get("notes", "")),
                ),
            )
        )

    parsed_rules.sort(key=lambda r: (r.priority, r.rule_id))
    return AgentConfig(
        name=str(raw.get("name", "ark-kvm-microagent")),
        sources=sources,
        armed=bool(raw.get("armed", False)),
        debounce_ms=debounce_ms,
        no_signal_debounce_ms=no_signal_debounce_ms,
        manual_override_cooldown_ms=manual_override_cooldown_ms,
        respect_active_control_mode=bool(raw.get("respect_active_control_mode", True)),
        respect_popup_or_osd=bool(raw.get("respect_popup_or_osd", True)),
        max_transitions_per_minute=max_tpm,
        max_consecutive_errors=max_errs,
        saved_preview_index=saved_preview_index,
        saved_preview_name=str(raw.get("saved_preview_name", "ArkMicroagentManaged")),
        rules=tuple(parsed_rules),
    )


def load_config(path: Path) -> AgentConfig:
    with path.open("r", encoding="utf-8") as f:
        return load_config_dict(json.load(f))


def evaluate_rules(config: AgentConfig, classifications: Dict[str, ClassifiedTiming]) -> Optional[PolicyRule]:
    """Return highest-priority matching rule, or None."""
    for rule in config.rules:
        if rule.matches(classifications):
            return rule
    return None
