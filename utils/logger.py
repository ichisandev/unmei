from services.chatbot import memory


# print message info in terminal
def message_print(message):
    print(message)
    # print(str(message.channel.id))
    print(message.author)
    print(memory.get_chat_history(str(message.channel.id)))
