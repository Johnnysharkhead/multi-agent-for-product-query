import os
from typing import Optional
from dotenv import load_dotenv
from langfuse.langchain import CallbackHandler

# Load environment variables
load_dotenv()


class LangFuseConfig:
    
    def __init__(self):

        # Determine if LangFuse monitoring is enabled (default to true if not set)
        self.enabled = os.getenv("LANGFUSE_ENABLED", "true").lower() == "true" 

        # Load necessary keys and host for LangFuse
        self.public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
        self.secret_key = os.getenv("LANGFUSE_SECRET_KEY")
        self.host = os.getenv("LANGFUSE_HOST", "LANGFUSE_BASE_URL")

        # Optional debug mode for more verbose logging from LangFuse
        self.debug = os.getenv("LANGFUSE_DEBUG", "false").lower() == "true" 
        
        # Validate configuration
        if self.enabled and (not self.public_key or not self.secret_key):
            raise ValueError(
                "LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY variables are required"
            )
    
    
    # initialize the LangFuse callback handler with optional session name, user id, and tags for better traceability in the LangFuse dashboard
    def get_langfuse_handler(
        self, 
        session_id: Optional[str] = None,
        user_id: Optional[str] = None, 
        tags: Optional[list[str]] = None 
    ) -> Optional[CallbackHandler]:
        """
        Get a configured LangFuse callback handler.
        
        Args:
            session_id: ID for the trace session (e.g., "user_question", "agent_workflow")
            user_id: User ID for tracking
            tags: List of tags for this trace
            
        Returns:
            CallbackHandler if enabled, None otherwise
        """
        if not self.enabled:
            return None
        
        try:
            # CallbackHandler reads credentials automatically from environment variables:
            # - LANGFUSE_PUBLIC_KEY
            # - LANGFUSE_SECRET_KEY
            # - LANGFUSE_HOST
            
            # Note: Session/trace metadata should be set via LangChain's RunnableConfig,
            # not in the CallbackHandler constructor.
            handler = CallbackHandler()
            return handler
        
        except Exception as e:
            print(f"Warning: Failed to initialize LangFuse handler: {e}")
            return None
    
    def is_enabled(self) -> bool:
        """Check if LangFuse monitoring is enabled."""
        return self.enabled


# Global LangFuse configuration instance

#当模块被导入时，LangFuseConfig() 会立即执行，读取环境变量并进行配置验证。
#如果配置正确，langfuse_config 将成为一个全局可用的配置对象，应用程序中的其他部分可以通过导入LangFuseConfig类中的get_langfuse_handler 函数来获取预配置的 LangFuse 回调处理器。
langfuse_config = LangFuseConfig()



# Convenience function to get a LangFuse handler with common parameters, for easier use throughout the application
def get_langfuse_handler(
    session_id: Optional[str] = None,
    user_id: Optional[str] = None,
    tags: Optional[list[str]] = None
) -> Optional[CallbackHandler]:

    return langfuse_config.get_langfuse_handler(
        session_id = session_id,
        user_id = user_id,
        tags = tags
    )
