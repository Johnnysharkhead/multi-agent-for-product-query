import json
import logging
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv
from langchain_community.tools import tool
import requests

load_dotenv()

@tool
def api_query_base_on_itemId(item_id: str) -> str:
    """
    Query comprehensive product information from the PIA API based on itemId.

    Input: itemId of the item, only number nothing else (e.g., "58170")
    
    Output: A structured summary of the product including basic info, properties, 
            relations (compatible/implicitlycompatible/replaces/replacedby), parent hierarchy, and version info.
    """

    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = APIFetcher(config)
    
    try:
        data = fetcher.fetch_item(item_id)
        return _format_product_data(item_id, data)
    
    except Exception as e:
        return f"Error: {str(e)}"


def _format_product_data(item_id: str, data: dict) -> str:
    """Format raw PIA API response into a structured, readable summary."""
    
    sections = []
    
    # === Basic Info ===
    basic = (
        f"[Basic Info]\n"
        f"  Item ID: {data.get('id', 'N/A')}\n"
        f"  Name: {data.get('name', 'N/A')}\n"
        f"  Type: {data.get('type', 'N/A')}\n"
        f"  Category: {data.get('category', 'N/A')}\n"
        f"  State: {data.get('state', 'N/A')}\n"
        f"  External: {data.get('external', 'N/A')}\n"
        f"  Created: {data.get('created', 'N/A')}"
    )
    sections.append(basic)
    
    # === Parent Hierarchy ===
    parents = data.get("parents", [])
    if parents:
        parent_lines = ["[Parent Hierarchy]"]
        for p in parents:
            parent_lines.append(f"  - {p.get('type', '?')}: {p.get('name', '?')} (ID: {p.get('id', '?')})")
        sections.append("\n".join(parent_lines))
    
    """
    # === Properties (top technical specs) ===
    properties = data.get("properties", [])
    if properties:
        prop_lines = [f"[Properties] (Total: {len(properties)}, showing up to 30)"]
        for prop in properties[:30]:
            name = prop.get("propertyName", "?")
            value = prop.get("value", "?")
            unit = prop.get("unitAbbreviation", "")
            unit_str = f" {unit}" if unit else ""
            prop_lines.append(f"  - {name}: {value}{unit_str}")
        sections.append("\n".join(prop_lines))
    """
    
    """
    # === Children (SalesUnits / ProductVariants) ===
    children = data.get("children", [])
    if children:
        child_lines = [f"[Children / SalesUnits] (Total: {len(children)})"]
        for child in children[:10]:
            part_no = child.get("partNo", "N/A")
            part_desc = child.get("partDesc", child.get("name", "?"))
            child_type = child.get("type", "?")
            child_lines.append(f"  - [{child_type}] {part_no}: {part_desc} (ID: {child.get('id', '?')})")
        sections.append("\n".join(child_lines))
    """
    
    # === Relations ===
    relations = data.get("relations", [])
    if relations:
        for rel in relations:
            rel_type = rel.get("type", "unknown")
            items = rel.get("items", [])
            if items:
                rel_lines = [f"[Relation: {rel_type}] (Total: {len(items)}, showing up to 10)"]
                for item in items[:10]:
                    rel_lines.append(f"  - {item.get('name', '?')} (ID: {item.get('id', '?')}, Type: {item.get('type', '?')}, Category: {item.get('category', 'N/A')})")
                sections.append("\n".join(rel_lines))
    
    # === Versions ===
    versions = data.get("versions", [])
    if versions:
        ver_lines = [f"[Versions] (Total: {len(versions)})"]
        for ver in versions[:10]:
            ver_lines.append(f"  - Part No: {ver.get('partno', '?')}, Region: {ver.get('versions', '?')}")
        sections.append("\n".join(ver_lines))
    
    result = f"=== Product Data for Item {item_id} ===\n" + "\n\n".join(sections)
    
    print(f"API query result for itemId {item_id} - Name: {data.get('name', 'N/A')}, Category: {data.get('category', 'N/A')}")
    return result


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  # API密钥（从环境变量读取）
    auth_header: str = "Authorization"  # 认证头名称
    auth_prefix: str = "Bearer"  # 认证前缀 (Bearer/ApiKey等)


class APIFetcher:
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling
        
        # set default headers
        self.session.headers["accept"] = "application/json" # tell the server we want JSON response

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self, item_id: str) -> Dict[str, Any]:

        url = f"{self.config.base_url}/items/{item_id}"
        return self._fetch_with_retry(url)
    
    def _fetch_with_retry(self, url: str) -> Dict[str, Any]:
        """带重试的数据获取"""
        
        for attempt in range(1, self.config.retry_count + 1):
            
            try:
                response = self.session.get(url, timeout=self.config.timeout)
                response.raise_for_status()
                
                data = response.json()
                return data
            
            except requests.exceptions.RequestException as e:
                
                if attempt == self.config.retry_count:
                    raise
                time.sleep(self.config.retry_delay)
        
        raise RuntimeError("Unexpected retry loop exit")
    
    def close(self):
        self.session.close()


def main():
    
    config = APIConfig(
        api_key=os.getenv("PIA_GATEWAY_TOKEN")
    )

    fetcher = APIFetcher(config)
    
    try:
        item_id = "58170"
        data = fetcher.fetch_item(item_id)
        
        data_category = data.get("category", "N/A")
        data_name = data.get("name", "N/A")
        data_parent_id = data.get("parentId", "N/A")
    
        print(f"Categories of item {item_id} is: {data_category}")
        print(f"Name of item {item_id} is: {data_name}")
        print(f"ParentId of item {item_id} is: {data_parent_id}")
        
    except Exception as e:
        print(f"\nError: {e}")
        
    finally:
        fetcher.close()


if __name__ == "__main__":
    main()