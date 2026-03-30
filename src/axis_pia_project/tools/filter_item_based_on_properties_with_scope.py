import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv
from langchain_community.tools import tool

load_dotenv()


@tool
def filter_item_based_on_properties_with_scope(scoped_property_conditions: str) -> str:
    """
    Queries the PIA /search API using BOTH property filters and a user-specified scope root.

    Use this tool when the user asks for property filtering within a specific range,
    for example:
    - "Find items with hwId 7E7.1 OR 7E7.2 under M50 Series"
    - "Within M5000 model, find items matching ..."

    Input (JSON string):
    {
            "queryMode": "scoped_filter",      // optional: scoped_filter|hierarchy_only (default: scoped_filter)
            "hierarchyOnly": false,             // optional legacy switch, true => queryMode=hierarchy_only
        "hierarchyMode": "full_tree", // optional for hierarchy_only: direct_children|full_tree
        "returnTree": false,              // optional for hierarchy_only full_tree: return tree structure instead of flattened nodes
      "propertyFilterMap": {"hwId": "7E7.1 OR 7E7.2"},
      "scopeQuery": "M50",
      "scopeType": "Series",      // optional: Series|Model|Product|ProductVariant|SalesUnit|Lines
      "scopeId": 22932,             // optional, if omitted tool resolves from scopeQuery
      "granularity": ["Series", "Model", "Product", "ProductVariant", "SalesUnit"],
      "vendorType": "Axis",
      "includesubcategories": true,
      "depth": 8,
      "subNodesAsRoot": false
    }

    Notes:
    - propertyFilterMap is optional in scoped_filter mode. If omitted, the tool performs scope-only retrieval and filters by granularity.
    - propertyFilterMap is optional in hierarchy_only mode.
    - hierarchy_only default is full-tree retrieval in one API call.
    - hierarchy_only can run full-tree retrieval in one API call by setting "hierarchyMode": "full_tree".
    - At least one of scopeId or scopeQuery is required.
    - This tool is for scoped searches only; for global property search use filter_item_based_on_properties_conditions.
    """

    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = ScopedPropertyFetcher(config)
    hierarchy_only_mode = False

    try:
        if isinstance(scoped_property_conditions, str):
            parsed_input = json.loads(scoped_property_conditions)
        else:
            parsed_input = scoped_property_conditions

        if isinstance(parsed_input, dict):
            query_mode = str(parsed_input.get("queryMode", "")).strip().lower()
            hierarchy_flag = parsed_input.get("hierarchyOnly", False)
            hierarchy_only_mode = query_mode == "hierarchy_only" or hierarchy_flag is True
    except Exception:
        hierarchy_only_mode = False

    try:
        result = fetcher.fetch_item(scoped_property_conditions)
        if not result:
            if hierarchy_only_mode:
                return []
            return "Error: No items found for the given property conditions within the specified scope."
        return result
    except Exception as e:
        return f"Error: {str(e)}"
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None
    auth_header: str = "Authorization"
    auth_prefix: str = "Bearer"


class ScopedPropertyFetcher:
    ALLOWED_SCOPE_TYPES = {"Series", "Model", "Product", "ProductVariant", "SalesUnit", "Lines", "Line"}
    DEFAULT_GRANULARITY = ["Series", "Model", "Product", "ProductVariant", "SalesUnit"]
    ALLOWED_QUERY_MODES = {"scoped_filter", "hierarchy_only"}
    ALLOWED_HIERARCHY_MODES = {"direct_children", "full_tree"}

    def __init__(self, config: Optional[APIConfig] = None):
        self.config = config or APIConfig()
        self.session = requests.Session()
        self.session.headers["accept"] = "application/json"
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip()
        self.session.headers[self.config.auth_header] = auth_value


    def fetch_item(self, scoped_property_conditions: Any) -> list[Dict[str, Any]]:
        # step 1: parse and validate input, normalize into a consistent dict format
        payload = self._parse_input(scoped_property_conditions)
        query_mode = payload["queryMode"]
        
        # step 2: determine scope id if not provided, using scopeQuery and scopeType
        property_filter_map = payload.get("propertyFilterMap")
        scope_query = self._normalize_scope_query(payload.get("scopeQuery"))
        scope_type = self._normalize_scope_type(payload.get("scopeType"))
        scope_id = payload.get("scopeId")

        if not scope_id and not scope_query:
            raise ValueError("Either scopeId or scopeQuery must be provided for scoped filtering.")

        if not scope_id:
            scope_id = self._resolve_scope_id(scope_query=scope_query, scope_type=scope_type, vendor_type=payload["vendorType"])
            if not scope_id:
                raise ValueError(f"Could not resolve scope id from scopeQuery='{scope_query}' and scopeType='{scope_type}'.")

        if query_mode == "hierarchy_only":
            return self._fetch_hierarchy_only(payload=payload, scope_id=scope_id, scope_query=scope_query)

        granularity = self._normalize_granularity(payload.get("granularity"))

        search_params = {
            "vendorType": payload["vendorType"], 
            "includesubcategories": str(payload["includesubcategories"]).lower(), 
            "id": str(scope_id), # such as P33 Series id 22932 or M5000 Model id 22939 (Narrow down to different level filtering out based on user input)
            "depth": str(payload["depth"]),
            "subNodesAsRoot": str(payload["subNodesAsRoot"]).lower(),
        }
        if isinstance(property_filter_map, dict) and property_filter_map:
            search_params["propertyFilterMap"] = json.dumps(property_filter_map)

        query_for_root_mode = payload.get("q") or self._default_scope_search_q(scope_query)
        if query_for_root_mode:
            search_params["q"] = query_for_root_mode

        url = f"{self.config.base_url}/search" # new endpoint from PIA team
        data = self._fetch_with_retry(url, search_params)

        flattened = self._flatten_tree_nodes(data)
        filtered = [node for node in flattened if node.get("type") in granularity]

        return filtered



    def _parse_input(self, scoped_property_conditions: Any) -> Dict[str, Any]:
        if isinstance(scoped_property_conditions, str):
            try:
                parsed = json.loads(scoped_property_conditions)
            except json.JSONDecodeError:
                from urllib.parse import unquote
                parsed = json.loads(unquote(scoped_property_conditions))
        else:
            parsed = scoped_property_conditions

        if not isinstance(parsed, dict):
            raise ValueError("scoped_property_conditions must be a JSON object.")

        query_mode = self._normalize_query_mode(parsed.get("queryMode"), parsed.get("hierarchyOnly", False))
        parsed["queryMode"] = query_mode

        property_filter_map = parsed.get("propertyFilterMap")
        if query_mode == "scoped_filter" and property_filter_map is None and all(isinstance(k, str) for k in parsed.keys()):
            if "scopeQuery" not in parsed and "scopeId" not in parsed and "granularity" not in parsed:
                raise ValueError(
                    "Scoped tool requires propertyFilterMap plus scopeQuery or scopeId. "
                    "For global search, use filter_item_based_on_properties_conditions."
                )

        if property_filter_map is not None and isinstance(property_filter_map, str):
            property_filter_map = json.loads(property_filter_map)

        if property_filter_map is not None and not isinstance(property_filter_map, dict):
            raise ValueError("propertyFilterMap must be a JSON object when provided.")

        if isinstance(property_filter_map, dict):
            parsed["propertyFilterMap"] = property_filter_map
        parsed.setdefault("vendorType", "Axis")
        parsed.setdefault("includesubcategories", True)
        parsed.setdefault("depth", 8)
        parsed.setdefault("subNodesAsRoot", False)
        parsed.setdefault("hierarchyMode", "full_tree")

        return parsed

    def _normalize_query_mode(self, raw_query_mode: Any, hierarchy_only_flag: Any) -> str:
        if isinstance(hierarchy_only_flag, bool) and hierarchy_only_flag:
            return "hierarchy_only"

        if not isinstance(raw_query_mode, str):
            return "scoped_filter"

        candidate = raw_query_mode.strip().lower()
        if candidate in self.ALLOWED_QUERY_MODES:
            return candidate

        return "scoped_filter"

    def _normalize_hierarchy_mode(self, raw_hierarchy_mode: Any) -> str:
        if not isinstance(raw_hierarchy_mode, str):
            return "full_tree"
        candidate = raw_hierarchy_mode.strip().lower()
        if candidate in self.ALLOWED_HIERARCHY_MODES:
            return candidate
        return "full_tree"

    # The following helper methods are for normalizing and resolving scope types and ids, as well as flattening the tree structure returned by the API for easier filtering.
    def _normalize_scope_type(self, raw_scope_type: Any) -> Optional[str]:
        if not isinstance(raw_scope_type, str):
            return None
        candidate = raw_scope_type.strip()
        if not candidate:
            return None
        normalized_lower = candidate.lower()
        if normalized_lower in {"line", "lines"}:
            return "Lines"
        for allowed in ("Series", "Model", "Product", "ProductVariant", "SalesUnit"):
            if normalized_lower == allowed.lower():
                return allowed
        return None

    def _normalize_scope_query(self, raw_scope_query: Any) -> Optional[str]:
        if not isinstance(raw_scope_query, str):
            return None

        normalized = raw_scope_query.strip()
        if not normalized:
            return None

        normalized = re.sub(r"\blines\b", "line", normalized, flags=re.IGNORECASE)
        normalized = re.sub(r"\s+", " ", normalized).strip()

        removable_prefixes = {
            "in", "under", "within", "inside", "at", "on", "for", "of",
            "the", "a", "an", "axis",
        }
        tokens = normalized.split()
        while tokens and tokens[0].lower() in removable_prefixes:
            tokens.pop(0)

        normalized = " ".join(tokens).strip()
        return normalized or None

    def _normalize_granularity(self, raw_granularity: Any) -> list[str]:
        if raw_granularity is None:
            return self.DEFAULT_GRANULARITY

        if isinstance(raw_granularity, str):
            candidates = [raw_granularity]
        elif isinstance(raw_granularity, list):
            candidates = [x for x in raw_granularity if isinstance(x, str)]
        else:
            return self.DEFAULT_GRANULARITY

        normalized = []
        allowed_lower_map = {name.lower(): name for name in self.DEFAULT_GRANULARITY + ["Lines", "Line"]}
        for item in candidates:
            key = item.strip().lower()
            if not key:
                continue
            if key in allowed_lower_map:
                canonical = allowed_lower_map[key]
                if canonical == "Line":
                    canonical = "Lines"
                if canonical not in normalized:
                    normalized.append(canonical)

        return normalized or self.DEFAULT_GRANULARITY

    # User input the natural language scope query such as "M50 Series", we need to resolve it to a specific scope id by calling the API. The scope type (Series, Model, Product, etc.) can help improve the accuracy of the resolution, but if it's not provided, we will try to resolve based on the name matching alone.
    def _resolve_scope_id(self, scope_query: str, scope_type: Optional[str], vendor_type: str) -> Optional[int]:
        scored = []
        query_candidates = self._build_scope_query_candidates(scope_query)

        url = f"{self.config.base_url}/search"
        for query_candidate in query_candidates:
            params = {
                "vendorType": vendor_type,
                "q": query_candidate,
                "includesubcategories": "true",
            }
            data = self._fetch_with_retry(url, params)
            nodes = self._flatten_tree_nodes(data)

            query_lower = query_candidate.lower()
            for node in nodes:
                node_type = str(node.get("type", ""))
                node_name = str(node.get("name", ""))
                if query_lower not in node_name.lower():
                    continue

                score = 0
                if scope_type and node_type.lower() == scope_type.lower():
                    score += 5
                if node_name.lower() == query_lower:
                    score += 3
                elif query_lower in node_name.lower():
                    score += 1
                if query_candidate != scope_query:
                    score -= 1

                scored.append((score, node))

        if not scored:
            return None

        scored.sort(key=lambda item: item[0], reverse=True)
        chosen = scored[0][1]
        return chosen.get("id")

    def _build_scope_query_candidates(self, scope_query: str) -> list[str]:
        base = scope_query.strip()
        candidates = [base]

        lowered = base.lower()
        suffix_map = {
            " line": 5,
            " lines": 6,
            " series": 7,
            " model": 6,
            " family": 7,
        }
        for suffix, size in suffix_map.items():
            if lowered.endswith(suffix):
                stripped = base[:-size].strip()
                if stripped:
                    candidates.append(stripped)

        unique_candidates = []
        seen = set()
        for candidate in candidates:
            key = candidate.lower()
            if key in seen:
                continue
            seen.add(key)
            unique_candidates.append(candidate)

        return unique_candidates

    def _default_scope_search_q(self, scope_query: Optional[str]) -> Optional[str]:
        if not isinstance(scope_query, str) or not scope_query.strip():
            return None
        candidates = self._build_scope_query_candidates(scope_query)
        if not candidates:
            return None
        return candidates[-1]

    def _flatten_tree_nodes(self, payload: Any) -> list[Dict[str, Any]]:
        if isinstance(payload, list):
            stack = list(payload)
        elif isinstance(payload, dict):
            stack = [payload]
        else:
            return []

        flattened: list[Dict[str, Any]] = []
        child_keys = ("nodes", "children", "subNodes", "items")

        while stack:
            current = stack.pop()
            if not isinstance(current, dict):
                continue
            flattened.append(current)
            for key in child_keys:
                children = current.get(key)
                if isinstance(children, list):
                    stack.extend(children)

        return flattened

    def _fetch_hierarchy_only(self, payload: Dict[str, Any], scope_id: Any, scope_query: Optional[str]) -> list[Dict[str, Any]]:
        hierarchy_mode = self._normalize_hierarchy_mode(payload.get("hierarchyMode"))
        if hierarchy_mode == "direct_children":
            return self._fetch_direct_children(scope_id)

        search_url = f"{self.config.base_url}/search"
        search_params = {
            "id": str(scope_id),
            "vendorType": payload.get("vendorType", "Axis"),
            "includesubcategories": str(payload.get("includesubcategories", True)).lower(),
            "depth": str(payload.get("depth", 8)),
            "subNodesAsRoot": str(payload.get("subNodesAsRoot", False)).lower(),
        }

        query_for_root_mode = payload.get("q") or self._default_scope_search_q(scope_query)
        if query_for_root_mode:
            search_params["q"] = query_for_root_mode

        search_data = self._fetch_with_retry(search_url, search_params)

        roots: list[Dict[str, Any]] = []
        if isinstance(search_data, list):
            roots = [node for node in search_data if isinstance(node, dict)]
        elif isinstance(search_data, dict):
            roots = [search_data]

        if not roots:
            return []

        if payload.get("returnTree") is True:
            return roots

        granularity = self._normalize_granularity(payload.get("granularity"))
        flattened = self._flatten_tree_nodes(roots)
        filtered = [node for node in flattened if node.get("type") in granularity]
        return filtered

    def _fetch_direct_children(self, scope_id: Any) -> list[Dict[str, Any]]:
        url = f"{self.config.base_url}/items/{scope_id}"
        data = self._fetch_with_retry(url)
        scope_name = data.get("name") if isinstance(data, dict) else None
        if isinstance(data, dict):
            for key in ("children", "nodes", "subNodes", "items"):
                value = data.get(key)
                if isinstance(value, list) and value:
                    return value

        search_url = f"{self.config.base_url}/search"
        search_params = {
            "id": str(scope_id),
            "vendorType": "Axis",
            "includesubcategories": "true",
            "depth": "1",
            "subNodesAsRoot": "false",
        }
        if isinstance(scope_name, str) and scope_name.strip():
            search_params["q"] = scope_name.strip()
        search_data = self._fetch_with_retry(search_url, search_params)

        roots: list[Dict[str, Any]] = []
        if isinstance(search_data, list):
            roots = [node for node in search_data if isinstance(node, dict)]
        elif isinstance(search_data, dict):
            roots = [search_data]

        if not roots:
            return []

        target_root = None
        for node in roots:
            if str(node.get("id")) == str(scope_id):
                target_root = node
                break
        if target_root is None:
            target_root = roots[0]

        for key in ("nodes", "children", "subNodes", "items"):
            value = target_root.get(key)
            if isinstance(value, list):
                return value

        return []

    def _fetch_with_retry(self, url: str, params: Optional[Dict[str, Any]] = None) -> Any:
        for attempt in range(1, self.config.retry_count + 1):
            try:
                response = self.session.get(url, params=params, timeout=self.config.timeout)
                if response.status_code == 404:
                    try:
                        error_data = response.json()
                        if "does not contain any items" in error_data.get("message", ""):
                            return []
                    except Exception:
                        pass
                response.raise_for_status()
                return response.json()
            except requests.exceptions.RequestException:
                if attempt < self.config.retry_count:
                    time.sleep(self.config.retry_delay)
                else:
                    raise

        raise RuntimeError("Unexpected retry loop exit")

    def close(self):
        self.session.close()
