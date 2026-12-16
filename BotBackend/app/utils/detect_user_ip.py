from fastapi import Request

def get_client_ip(request: Request) -> str:
    # 1. Sabse pehle X-Forwarded-For header check karo (Cloudflare/AWS mostly yeh use karte hain)
    x_forwarded_for = request.headers.get("x-forwarded-for")
    if x_forwarded_for:
        # Agar multiple proxies hain, toh IPs comma se separated aati hain.
        # Sabse pehli IP actual user ki hoti hai.
        real_ip = x_forwarded_for.split(",")[0].strip()
        return real_ip
    
    # 2. Agar Nginx wagerah X-Real-IP bhej raha hai
    x_real_ip = request.headers.get("x-real-ip")
    if x_real_ip:
        return x_real_ip.strip()
    
    # 3. Agar koi proxy nahi hai (jaise local testing me)
    return request.client.host