import time
import imaplib
import email
from sms import send_text_via_email
import logging
from deepgram import DeepgramClient, PrerecordedOptions, FileSource
import os
import aiohttp
import asyncio
import json

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# SET IMAP CREDENTIALS
EMAIL_ADDRESS = "You can set your email address here but it is recommended to use a .env"
EMAIL_PASSWORD = "please use a .env"

DEEPGRAM_API_KEY = "Create a free DeepGram account for free transcriptions or use another provider."

# IMAP Settings (for Gmail)
IMAP_SERVER = "imap.gmail.com"
IMAP_PORT = 993

conversation = []

# Authorized phone number and email setup
AUTHORIZED_NUMBER = "Your number"
CARRIER_GATEWAY = "Your carrier's domain ex: txt.bell.ca"
AUTHORIZED_EMAIL = f"{AUTHORIZED_NUMBER}@{CARRIER_GATEWAY}"

def is_authorized_sender(email_from):
    """Check if the email is from the authorized phone number or email address."""
    return AUTHORIZED_EMAIL.lower() in email_from.lower()

async def reply(word, session):
    try:
        payload = {
            "content": f"SMS: {word}"  
        }

        headers = {
            "Content-Type": "application/json"
        }

        logging.info(f"Sending request with payload: {payload}") 

        async with session.post(
                "http://127.0.0.1:5000/query",
                json=payload,
                headers=headers
        ) as response:
            if response.status == 400:
                error_text = await response.text()
                logging.error(f"Bad request error: {error_text}")
                return "Sorry, there was an error processing your request. Please try again."

            response.raise_for_status()
            response_data = await response.json()

            if isinstance(response_data, dict):
                response_text = response_data.get("response", "No response from server")
            else:
                logging.error(f"Unexpected response format: {response_data}")
                return "Received unexpected response format from server"

            conversation.append({"role": "user", "content": word})
            conversation.append({"role": "assistant", "content": response_text})
            return response_text

    except aiohttp.ClientError as e:
        logging.error(f"Network error communicating with endpoint: {e}")
        return "Sorry, there was a network error. Please try again later."
    except json.JSONDecodeError as e:
        logging.error(f"Error decoding JSON response: {e}")
        return "Sorry, received invalid response from server."
    except Exception as e:
        logging.error(f"Unexpected error in reply: {e}")
        return f"An unexpected error occurred: {str(e)}"

async def transcribe_with_deepgram(f):
    try:
        deepgram = DeepgramClient(DEEPGRAM_API_KEY)

        options = PrerecordedOptions(
            model="nova-2",
            language="en",
            punctuate=True,
            diarize=False
        )

        with open(f, 'rb') as audio_file:
            buffer = audio_file.read()

        payload: FileSource = {
            "buffer": buffer,
        }

        # Use the current recommended API structure
        response = await deepgram.listen.rest.v("1").transcribe_file(payload, options)

        # Check if the response contains results
        if response and hasattr(response, 'results') and response.results.channels:
            transcript = response.results.channels[0].alternatives[0].transcript
            return transcript
        else:
            logging.error("No transcript found in Deepgram response")
            return ""

    except Exception as e:
        logging.error(f"Deepgram transcription error: {e}")
        return str(e)

async def check_email(session):
    try:
        # Ensure tmp directory exists
        os.makedirs("./tmp", exist_ok=True)

        with imaplib.IMAP4_SSL(IMAP_SERVER, IMAP_PORT) as mail:
            logging.info("Attempting to log in to email...")
            mail.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
            mail.select("inbox")

            status, messages = mail.search(None, 'UNSEEN')
            email_ids = messages[0].split()

            for email_id in email_ids:
                try:
                    status, msg_data = mail.fetch(email_id, '(RFC822)')
                    for response_part in msg_data:
                        if isinstance(response_part, tuple):
                            msg = email.message_from_bytes(response_part[1])
                            email_from = msg["from"]

                            # Skip if not from authorized number or email
                            if not is_authorized_sender(email_from):
                                logging.warning(f"Unauthorized message from: {email_from}")
                                continue

                            email_processed = False

                            if msg.is_multipart():
                                for part in msg.walk():
                                    if part.get_content_type() == "audio/amr" and "attachment" in str(
                                            part.get("Content-Disposition", "")):
                                        file_name = part.get_filename()
                                        if not file_name:
                                            continue

                                        temp_file_path = os.path.join("./tmp", file_name)
                                        try:
                                            with open(temp_file_path, "wb") as temp_file:
                                                temp_file.write(part.get_payload(decode=True))

                                            transcription = await transcribe_with_deepgram(temp_file_path)
                                            if transcription:
                                                sms_answer = await reply(transcription, session)
                                                send_text_via_email(sms_answer)

                                            email_processed = True
                                        except Exception as e:
                                            logging.error(f"Error processing audio file: {e}")
                                        finally:
                                            if os.path.exists(temp_file_path):
                                                os.remove(temp_file_path)
                                        break

                            if not email_processed:
                                email_body = ""
                                if msg.is_multipart():
                                    for part in msg.walk():
                                        if part.get_content_type() == "text/plain":
                                            email_body = part.get_payload(decode=True).decode()
                                            break
                                else:
                                    email_body = msg.get_payload(decode=True).decode()

                                if email_body.strip():
                                    logging.info(f"Processing email from {email_from}")
                                    sms_answer = await reply(email_body, session)
                                    send_text_via_email(sms_answer)

                except Exception as e:
                    logging.error(f"Error processing individual email: {e}")
                    continue

    except imaplib.IMAP4.error as e:
        logging.error(f"IMAP Authentication Error: {e}")
        logging.error("Please check your email credentials and IMAP settings.")
    except Exception as e:
        logging.error(f"Unexpected error in check_email: {e}")

async def main():
    async with aiohttp.ClientSession() as session:
        while True:
            try:
                await check_email(session)
                await asyncio.sleep(10)
            except KeyboardInterrupt:
                logging.info("Program terminated by user.")
                break
            except Exception as e:
                logging.error(f"Error in main loop: {e}")
                await asyncio.sleep(10)  # Wait time before retrying.

if __name__ == "__main__":
    asyncio.run(main())
