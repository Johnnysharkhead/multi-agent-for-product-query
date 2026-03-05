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
def get_product_relations(item_id: str) -> str:
    """
    Query product relationship information from PIA API (compatible, implicitlyCompatible, replaces, replacedBy, includes).

    Use this tool when you need to find:
    - Compatible accessories or products for a given item
    - Products that can replace or are replaced by this item
    - Related products in the product ecosystem

    Input: itemId (number only, e.g., "58170")

    Output: Structured list of all related products with their IDs, names, types, and relationship types
    """

    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = APIFetcher(config)
    
    try:
        data = fetcher.fetch_item(item_id)

        return _format_product_data(item_id, data)
    
    except Exception as e:
        return f"Error: {str(e)}"


def _format_product_data(item_id: str, data: list) -> str:
    """Format raw PIA API response into a structured, readable summary."""
    
    sections = []
    
    # === Relations ===
    # The API returns a list directly, not a dict with "relations" key
    if isinstance(data, list) and data:
        for rel in data:
            rel_type = rel.get("type", "unknown")
            items = rel.get("items", [])
            if items:
                rel_lines = [f"[Relation: {rel_type}] (Total: {len(items)})"]
                # Show all relations
                for item in items:
                    rel_lines.append(f"  - {item.get('name', '?')} (ID: {item.get('id', '?')}, Type: {item.get('type', '?')}, Category: {item.get('category', 'N/A')})")
                sections.append("\n".join(rel_lines))
                print(f"✓ Found {len(items)} items for relation type: {rel_type}")
    
    if sections:
        result = f"=== Product Relations for Item {item_id} ===\n\n" + "\n\n".join(sections)
    else:
        result = f"=== Product Relations for Item {item_id} ===\n\nNo relations found."
    
    return result


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization" 
    auth_prefix: str = "Bearer" 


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

        url = f"{self.config.base_url}/items/{item_id}/relations"
        return self._fetch_with_retry(url)
    
    def _fetch_with_retry(self, url: str) -> Dict[str, Any]:

        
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
