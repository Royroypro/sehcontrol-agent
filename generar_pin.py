import winreg
import base64
import nacl.secret
import nacl.utils

def get_machine_uuid():
    """Lee el MachineGuid de Windows como lo hace RustDesk."""
    try:
        reg = winreg.ConnectRegistry(None, winreg.HKEY_LOCAL_MACHINE)
        key = winreg.OpenKey(reg, r"SOFTWARE\Microsoft\Cryptography")
        guid, _ = winreg.QueryValueEx(key, "MachineGuid")
        winreg.CloseKey(key)
        return guid.encode('utf-8')
    except Exception as e:
        print(f"Error obteniendo UUID: {e}")
        return b""

def rustdesk_encrypt_v00(plaintext):
    # 1. Preparar la LLAVE (32 bytes)
    # RustDesk toma el UUID y le hace resize a 32, rellenando con ceros
    uuid = get_machine_uuid()
    key_bytes = uuid.ljust(32, b'\x00')[:32]
    
    # 2. Preparar el NONCE (24 bytes de ceros según tu código Rust)
    # let nonce = secretbox::Nonce([0; secretbox::NONCEBYTES]);
    nonce = b'\x00' * 24
    
    # 3. Cifrar usando SecretBox (XSalsa20-Poly1305)
    box = nacl.secret.SecretBox(key_bytes)
    
    # secretbox.seal en Rust equivale a cifrar y devolver el mensaje con el MAC
    encrypted = box.encrypt(plaintext.encode('utf-8'), nonce)
    
    # El resultado de PyNaCl incluye el nonce al principio si no se especifica, 
    # pero como usamos uno fijo y RustDesk solo quiere el ciphertext + mac:
    # ciphertext_con_mac = encrypted.ciphertext
    
    # 4. Codificar en Base64 Original
    # Rust usa base64::encode(v, base64::Variant::Original)
    encoded = base64.b64encode(encrypted.ciphertext).decode('utf-8')
    
    # 5. Añadir prefijo de versión
    return "00" + encoded

def main():
    print("="*50)
    print("   RUSTDESK V00 ENCODER (LIBSODIUM MODE)")
    print("="*50)
    
    pin = input("[?] Introduce el PIN (ej. 123123): ").strip()
    
    if not pin:
        print("PIN vacío.")
        return

    try:
        resultado = rustdesk_encrypt_v00(pin)
        print(f"\n[*] UUID de la máquina: {get_machine_uuid().decode()}")
        print(f"[*] PIN original: {pin}")
        print("-" * 50)
        print(f'unlock_pin = "{resultado}"')
        print("-" * 50)
        print("\n¡Listo! Copia el valor en tu RustDesk2.toml")
    except Exception as e:
        print(f"Error crítico: {e}")

if __name__ == "__main__":
    main()