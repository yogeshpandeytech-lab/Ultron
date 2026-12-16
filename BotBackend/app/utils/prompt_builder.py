from typing import List, Dict, Any

class LLMPayloadBuilder:
    
    @staticmethod
    def build_prompt(
        system_prompt: str,
        user_query: str,
        chat_history_from_redis: List[Dict[str, Any]] = None,
        top_reranked_chunks: str = ""
    ) -> List[Dict[str, Any]]:
        """
        Generates the standard payload format to send to the LLM.
        """
        # 1. Main System Prompt se start karein
        prompt_payload = [
            {
                "role": "system",
                "content": system_prompt
            }
        ]
        
        # 2. Redis se aaya hua chat history (jisme pehle se summary add hai) unpack karke daalein
        if chat_history_from_redis:
            prompt_payload.extend(chat_history_from_redis)
            
        # 3. Top Reranked Chunks ko ek naye System role ke roop me add karein (Jaisa aapne request kiya)
        if top_reranked_chunks:
            prompt_payload.append({
                "role": "system",
                "content": top_reranked_chunks
            })
            
        # 4. Aakhir mein current User Query add karein
        prompt_payload.append({
            "role": "user",
            "content": user_query
        })
        
        return prompt_payload