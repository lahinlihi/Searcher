def test_only_changed_memo_content_counts_as_edited(tenders_app, client, make_user, make_tender, login):
    login(make_user())
    path = f'/api/tenders/{make_tender().id}/memos'
    created = client.post(path, json={'content': '처음'})
    assert created.status_code == 201
    assert created.json['created_at'] == created.json['updated_at']
    assert created.json['is_edited'] is False
    url = f"{path}/{created.json['id']}"
    assert client.put(url, json={'content': ' 처음 '}).json['is_edited'] is False
    assert client.put(url, json={'content': '수정'}).json['is_edited'] is True
    assert client.get(path).json[0]['is_edited'] is True
