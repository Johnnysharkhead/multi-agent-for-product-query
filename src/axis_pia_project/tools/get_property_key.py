import json
import logging
import os
import time
from typing import Any, Dict, Optional
from dataclasses import dataclass
from datetime import datetime

from dotenv import load_dotenv, main
from langchain_community.tools import tool
import requests

load_dotenv()

@tool
def get_property_key(property_wanted: str) -> Dict[str, str]:

    """
    The Axis product database contains thousands of properties, but only a subset is relevant for user queries. 
    This tool identifies which property keys are needed to answer a specific question about a product.
    
    **Input:**
    The name of a property that relevant to a user's question about an Axis product.
    
    **Output:**
    A dictionary mapping the original property name to the corresponding property key from the API response.
    For example, {"SOC": "platform"}
    """


    config = APIConfig(api_key=os.getenv("PIA_GATEWAY_TOKEN"))
    fetcher = PropertyKeyFetcher(config)

    propert_key_list = [] # in some cases, there might be multiple relevant keys for one property name, so we store them in a list and return all of them, which can be used by the next agent to query the property value based on itemId and property key.
        
    try:

        result = fetcher.fetch_item() 

        for item in result: 

            if property_wanted.lower() in item.get("propertyName", "").lower(): # check if the property_wanted is a substring of the property name in the result, which can help with the matching when there are multiple relevant keys
                
                print(f"Found relevant property key: {property_wanted.get('propertyName')} : {property_wanted.get('propertyKey')}")

                propert_key_found = {property_wanted: item.get("propertyKey")}

                propert_key_list.append(propert_key_found)
                
        if propert_key_list:
            return {"property_wanted": propert_key_list}
        
        else:
            print(f"Property '{property_wanted}' not found in the propert key retrieval result")
            return {"property_wanted": "Error: No Property key found"}
    

    except Exception as e:
        return {"property_wanted": f"Error: {str(e)}"}
    
    finally:
        fetcher.close()


@dataclass
class APIConfig:
    base_url: str = "https://gw-stage.int.csi-api.axis.com/int/pia_ext_stage/3.31.0/properties/"
    timeout: int = 30
    retry_count: int = 3
    retry_delay: int = 2
    api_key: Optional[str] = None  
    auth_header: str = "Authorization"  
    auth_prefix: str = "Bearer"  


class PropertyKeyFetcher:
    
    def __init__(self, config: Optional[APIConfig] = None):

        self.config = config or APIConfig() # initialize with default config if not provided
        self.session = requests.Session() # init session for connection pooling

        # set default headers
        self.session.headers["accept"] = "application/json"

        # set authentication settings in header
        auth_value = f"{self.config.auth_prefix} {self.config.api_key}".strip() # Bearer <token>
        self.session.headers[self.config.auth_header] = auth_value # Authorization : Bearer <token>
    
    
    
    def fetch_item(self) -> Dict[str, Any]:

        url = f"{self.config.base_url}"
            
        try:
            data = self._fetch_with_retry(url)
            if data: 
                return data  
            
        except Exception as e:
            print(f"  → Error querying: {e}")
   
        print(f"✗ No results found")
        return None
    

    
    def _fetch_with_retry(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        
        for attempt in range(1, self.config.retry_count + 1):
            
            try:
                response = self.session.get(url, params=params, timeout=self.config.timeout)
                
                # when 404, check if the response message contains "does not contain any items", which means there is no item for this type, then return empty result instead of raising exception
                if response.status_code == 404:
                    try:
                        error_data = response.json()
                        if "does not contain any items" in error_data.get("message", ""):
                            print(f"  → No items found for this type")
                            return {} # there is no item for this type, and it can try other types
                    except:
                        pass
                
                response.raise_for_status() # raise exception for other 4xx/5xx errors


                data = response.json()

                
                #if isinstance(data, list):
                    #print(f"  → There are {len(data)} properties in total.")

                return data # return the result if the API call is successful
            
            except requests.exceptions.RequestException as e:
                if attempt < self.config.retry_count:
                    print(f"  → Attempt {attempt} failed, retrying...")
                    time.sleep(self.config.retry_delay)
                else:
                    print(f"  → Error: {e}")
                    raise
        
        raise RuntimeError("Unexpected retry loop exit")
    
    def close(self):
        self.session.close()

