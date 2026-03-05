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
def get_basic_product_info(item_id: str) -> str:
    """
    Query basic product information from PIA API (name, type, category, state, creation date).

    Use this tool when you need to find:
    - Product name and official designation
    - Product type (e.g., ProductVariant, Product, ProductSeries)
    - Product category (e.g., NetworkCameras, Accessories)
    - Product state (e.g., RELEASED, NOT_RELEASED)
    - When the product was created in the system

    Input: itemId (number only, e.g., "58170")
    Output: Basic product metadata including ID, name, type, category, state, external flag, and creation date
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

    return f"=== The basic product data for Item {item_id} ===\n" + "\n\n".join(sections)
    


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

        url = f"{self.config.base_url}/items/{item_id}"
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


